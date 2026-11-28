"""Config flow: one entry per house; each controlled device is a subentry.

Adding a device: pick the HA device. Theater Assistant reads its model, inputs and
outputs (turning it on first if it is off and has never reported its inputs), then
you give its ports friendly names.
A device's settings are one page: name, what it is, room (HA area), then its
inputs (each fed by another device's output) and outputs (each plugged into
another device's input). A cable can be set from either end.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.selector import (
    AreaSelector,
    BooleanSelector,
    DeviceSelector,
    EntitySelector,
    EntitySelectorConfig,
    DeviceSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
from homeassistant.util import slugify

from .const import DOMAIN, ROLE_DISPLAY, ROLES, SUBENTRY_ACTIVITY, SUBENTRY_DEVICE
from .discover import Found, discover, needs_power_on
from .graph import make_plan
from .model import ConfigError, HouseConfig, parse_config
from .memory import memory
from .store import area_resolvers, house_dict

NOT_CONNECTED = "__none__"
# Turning a device on to read its inputs: how long to wait, and how often to look.
READ_TIMEOUT = 40
READ_POLL = 1.0
ROLE_LABELS = {
    "display": "TV or projector (display)",
    "processor": "Receiver or soundbar",
    "switch": "HDMI matrix or switch",
    "source": "Source (Fire TV, Blu-ray, game console, PC)",
}
# Entity domains a device's main entity can come from, best first.
_MAIN_DOMAINS = ("media_player", "switch", "select")


class TheaterAssistantConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 2

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(title="Theater Assistant", data={})
        return self.async_show_form(step_id="user")

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        # Rooms are worked out from the devices (a room = an area with a display).
        return {SUBENTRY_DEVICE: DeviceFlow, SUBENTRY_ACTIVITY: ActivityFlow}


def _role_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[SelectOptionDict(value=r, label=ROLE_LABELS[r]) for r in ROLES],
            mode=SelectSelectorMode.LIST,
        )
    )


class DeviceFlow(ConfigSubentryFlow):
    """Add a device, or change its room, name and connections."""

    # Helpers

    def _house_items(self) -> list[dict[str, Any]]:
        return house_dict(self._get_entry())["devices"]

    def _check(self, items: list[dict[str, Any]]) -> HouseConfig:
        """The whole house with these devices; ConfigError if it isn't usable."""
        data = house_dict(self._get_entry())
        data["devices"] = items
        return parse_config(data, *area_resolvers(self.hass))

    def _area_label(self, area_id: str | None) -> str:
        if not area_id:
            return "no area"
        _area_of, area_name = area_resolvers(self.hass)
        return area_name(area_id) or area_id

    # Add: pick the device, read it (turning it on if needed), then name its ports

    _found: Found | None = None
    _turned_on: bool = False
    _read_task: asyncio.Task | None = None
    _label: dict[str, Any] | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            device_id = user_input.get("ha_device")
            name = (user_input.get("name") or "").strip()
            if device_id:
                self._found = discover(self.hass, device_id)
                if self._found is None:
                    errors["ha_device"] = "no_entities"
                elif not self._found.main:
                    errors["ha_device"] = "no_entities"
                elif needs_power_on(self.hass, self._found):
                    return await self.async_step_read()
                else:
                    return await self.async_step_ports()
            elif not name:
                errors["base"] = "need_device_or_name"
            elif not user_input.get("area"):
                errors["area"] = "need_area"
            else:
                self._label = {"name": name, "area": user_input["area"]}
                return await self.async_step_ports()
        schema = vol.Schema(
            {
                vol.Optional("ha_device"): DeviceSelector(DeviceSelectorConfig()),
                vol.Optional("name"): TextSelector(),
                vol.Optional("area"): AreaSelector(),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )

    async def _async_read(self) -> None:
        """Turn the device on and wait until it reports its inputs."""
        found = self._found
        assert found is not None and found.main
        await self.hass.services.async_call(
            "media_player", "turn_on", target={"entity_id": found.main}, blocking=True
        )
        self._turned_on = True
        for _ in range(int(READ_TIMEOUT / READ_POLL)):
            state = self.hass.states.get(found.main)
            sources = state.attributes.get("source_list") if state else None
            if sources:
                memory(self.hass).remember(found.main, sources)
                return
            await asyncio.sleep(READ_POLL)

    async def async_step_read(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if self._read_task is None:
            self._read_task = self.hass.async_create_task(self._async_read())
        if not self._read_task.done():
            return self.async_show_progress(
                step_id="read",
                progress_action="read",
                progress_task=self._read_task,
                description_placeholders={"name": self._found.name if self._found else ""},
            )
        return self.async_show_progress_done(next_step_id="ports")

    async def _async_turn_back_off(self) -> None:
        if self._turned_on and self._found and self._found.main:
            await self.hass.services.async_call(
                "media_player", "turn_off", target={"entity_id": self._found.main}, blocking=False
            )
            self._turned_on = False

    async def async_step_ports(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        found = self._found
        if found is not None and self._turned_on:
            # Read again: the device has reported its inputs by now.
            refreshed = discover(self.hass, found.ha_device_id) or found
            found.inputs = refreshed.inputs or found.inputs
        errors: dict[str, str] = {}
        placeholders = {"error": "", "about": self._about(found)}
        # Only this form's answers count (HA may pass on an earlier step's input).
        if user_input is not None and "role" in user_input:
            item = self._new_item(user_input)
            try:
                self._check([*self._house_items(), item])
            except ConfigError as err:
                errors["base"] = "invalid"
                placeholders["error"] = str(err)
            else:
                await self._async_turn_back_off()
                return self.async_create_entry(
                    title=item["name"], data=item, unique_id=f"device_{item['id']}"
                )
        name = found.name if found else (self._label or {}).get("name", "")
        role = found.role if found else "source"
        schema: dict[Any, Any] = {
            vol.Required("name", default=name): TextSelector(),
            vol.Required("role", default=role): _role_selector(),
            vol.Optional("area"): AreaSelector(),
        }
        inputs = found.inputs if found else []
        outputs = found.outputs if found else {"out": {"name": "HDMI out"}}
        if inputs:
            schema[vol.Required("inputs")] = section(
                vol.Schema({vol.Optional(n, default=n): TextSelector() for n in inputs}),
                {"collapsed": False},
            )
        if outputs:
            schema[vol.Required("outputs")] = section(
                vol.Schema(
                    {
                        vol.Optional(port, default=spec.get("name") or port): TextSelector()
                        for port, spec in outputs.items()
                    }
                ),
                {"collapsed": False},
            )
        area = found.area if found else (self._label or {}).get("area")
        return self.async_show_form(
            step_id="ports",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(schema), {"area": area} if area else {}
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    @staticmethod
    def _about(found: Found | None) -> str:
        if found is None:
            return "A device Home Assistant can't control: it is only used to trace the wiring."
        model = " ".join(p for p in (found.manufacturer, found.model) if p)
        parts = [model] if model else []
        parts.append(f"{len(found.inputs)} inputs" if found.inputs else "no inputs reported")
        parts.append(f"{len(found.outputs)} outputs" if found.outputs else "no outputs")
        return " · ".join(parts)

    def _new_item(self, user_input: dict[str, Any]) -> dict[str, Any]:
        found = self._found
        name = (user_input.get("name") or "").strip() or (found.name if found else "Device")
        taken = {i.get("id") for i in self._house_items()}
        base = slugify(name) or "device"
        item_id, n = base, 2
        while item_id in taken:
            item_id, n = f"{base}_{n}", n + 1
        item: dict[str, Any] = {"id": item_id, "name": name, "role": user_input["role"]}
        if user_input.get("area"):
            item["area"] = user_input["area"]
        if found is None:
            item["label"] = True
            item["power"] = {"never_power": True}
            item["outputs"] = {"out": {"name": (user_input.get("outputs") or {}).get("out") or "HDMI out"}}
            return item
        item["ha_device"] = found.ha_device_id
        item["entities"] = dict(found.entities)
        if found.model:
            item["model"] = " ".join(p for p in (found.manufacturer, found.model) if p)
        names_in = user_input.get("inputs") or {}
        inputs: dict[str, dict[str, Any]] = {}
        for source in found.inputs:
            friendly = (names_in.get(source) or "").strip()
            if not friendly:
                continue  # left blank: not used
            port = slugify(source) or "input"
            while port in inputs:
                port += "_x"
            spec: dict[str, Any] = {"option": source} if found.matrix else {"source": source}
            if friendly != source:
                spec["name"] = friendly
            inputs[port] = spec
        if inputs:
            item["inputs"] = inputs
        names_out = user_input.get("outputs") or {}
        outputs: dict[str, dict[str, Any]] = {}
        for port, spec in found.outputs.items():
            out = {k: v for k, v in spec.items() if k == "select"}
            out["name"] = (names_out.get(port) or "").strip() or spec.get("name") or port
            outputs[port] = out
        if outputs:
            item["outputs"] = outputs
        elif user_input["role"] == ROLE_DISPLAY:
            item["outputs"] = []
        return item

    @callback
    def async_remove(self) -> None:
        """The dialog was closed before saving: turn the device back off."""
        if self._turned_on and self._found and self._found.main:
            self.hass.async_create_task(
                self.hass.services.async_call(
                    "media_player", "turn_off", target={"entity_id": self._found.main}
                )
            )
            self._turned_on = False

    # Settings: one page with name, room, inputs and outputs

    def _current(self) -> dict[str, Any]:
        return dict(self._get_reconfigure_subentry().data)

    def _room_text(self, house: HouseConfig, device_id: str) -> str:
        """For a display: its room and how each source gets there."""
        room = next((r for r in house.rooms.values() if r.display == device_id), None)
        if room is None:
            return ""
        lines = [f"Room {room.name} can watch:"]
        for source in room.sources:
            plan = make_plan(house, room.id, source)
            path = " → ".join(house.devices[h.device].name for h in reversed(plan.hops))
            lines.append(f"- {house.source_name(source)}: {path}")
        return "\n".join(lines) + "\n\n"

    @staticmethod
    def _matches(spec: dict[str, Any], label: str) -> bool:
        wanted = spec.get("option") or spec.get("source") or ""
        if label == wanted or label in (spec.get("aliases") or []):
            return True
        return spec.get("match") == "contains" and bool(wanted) and wanted.casefold() in label.casefold()

    @staticmethod
    def _is_matrix(item: dict[str, Any]) -> bool:
        outputs = item.get("outputs")
        return isinstance(outputs, dict) and any((o or {}).get("select") for o in outputs.values())

    @staticmethod
    def _output_ports(item: dict[str, Any]) -> list[str]:
        outputs = item.get("outputs") or ["out"]
        return list(outputs) if isinstance(outputs, (list, dict)) else ["out"]

    def _device_input_names(self, item: dict[str, Any]) -> list[str]:
        """What a device calls its inputs: its source list, or its matrix select options."""
        names: list[str] = []
        outputs = item.get("outputs")
        if isinstance(outputs, dict):
            for spec in outputs.values():
                state = self.hass.states.get((spec or {}).get("select") or "")
                if state is not None:
                    names.extend(state.attributes.get("options") or [])
        entities = item.get("entities") or {}
        main = entities.get("main") or entities.get("power")
        state = self.hass.states.get(main) if main else None
        if state is not None and state.domain == "media_player":
            names.extend(state.attributes.get("source_list") or [])
        if main and not names:
            names.extend(memory(self.hass).get(main))  # seen while it was on
        return [n for n in dict.fromkeys(names) if n]

    @staticmethod
    def _display(item: dict[str, Any], name: str, port: str | None) -> str:
        """An input as shown: its friendly name, with the device's own name if different."""
        friendly = ((item.get("inputs") or {}).get(port or "") or {}).get("name")
        return f"{friendly} ({name})" if friendly and friendly != name else name

    def _input_labels(self, item: dict[str, Any]) -> dict[str, str | None]:
        """A device's inputs as it names them -> the configured port for each (or None)."""
        inputs = item.get("inputs") or {}
        labels: dict[str, str | None] = {}
        for name in self._device_input_names(item):
            port = next((p for p, spec in inputs.items() if self._matches(spec, name)), None)
            if port is not None and port in labels.values():
                port = None
            labels[name] = port
        for port, spec in inputs.items():
            if port not in labels.values():
                labels[spec.get("option") or spec.get("source") or port] = port
        return labels

    def _port_label(self, item: dict[str, Any], port: str) -> str:
        ports = self._output_ports(item)
        outputs = item.get("outputs")
        friendly = (outputs.get(port) or {}).get("name") if isinstance(outputs, dict) else None
        if len(ports) == 1 and not friendly:
            return item["name"]
        return f"{item['name']} › {friendly or port.replace('_', ' ')}"

    @staticmethod
    def _link_value(item: dict[str, Any], port: str, ports: list[str]) -> str:
        return item["id"] if len(ports) == 1 else f"{item['id']}.{port}"

    def _select(self, options: list[SelectOptionDict]) -> SelectSelector:
        return SelectSelector(SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN))

    @staticmethod
    def _set_input(item: dict[str, Any], label: str, port: str | None, feed: str) -> dict[str, Any]:
        """Connect (or disconnect, feed == NOT_CONNECTED) one input of a device."""
        inputs = {p: dict(spec) for p, spec in (item.get("inputs") or {}).items()}
        if feed == NOT_CONNECTED:
            if port is not None and port in inputs:
                inputs[port].pop("from", None)
                if set(inputs[port]) <= {"source", "option", "match", "name"}:
                    del inputs[port]
        else:
            if port is None:
                port = slugify(label) or "input"
                while port in inputs:
                    port += "_x"
                inputs[port] = {"option": label} if DeviceFlow._is_matrix(item) else {"source": label}
            inputs[port]["from"] = feed
        return {**item, "inputs": inputs}

    @staticmethod
    def _name_fields(item: dict[str, Any], own_ports: list[str]) -> dict[Any, Any]:
        """One text field per connected input and per output, holding its friendly name."""
        fields: dict[Any, Any] = {}
        for port, spec in (item.get("inputs") or {}).items():
            own = spec.get("source") or spec.get("option") or port
            fields[vol.Optional(f"Input: {own}", default=spec.get("name") or own)] = TextSelector()
        outputs = item.get("outputs")
        for port in own_ports:
            spec = outputs.get(port) if isinstance(outputs, dict) else None
            default = (spec or {}).get("name") or ("HDMI out" if port == "out" else port.replace("_", " "))
            fields[vol.Optional(f"Output: {port}", default=default)] = TextSelector()
        return fields

    @staticmethod
    def _apply_names(item: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
        inputs = {p: dict(spec) for p, spec in (item.get("inputs") or {}).items()}
        for port, spec in inputs.items():
            own = spec.get("source") or spec.get("option") or port
            new = (names.get(f"Input: {own}") or "").strip()
            if new and new != own:
                spec["name"] = new
            else:
                spec.pop("name", None)
        outputs = item.get("outputs") or ["out"]
        if not isinstance(outputs, dict):
            outputs = {port: {} for port in outputs}
        outputs = {p: dict(spec or {}) for p, spec in outputs.items()}
        for port, spec in outputs.items():
            new = (names.get(f"Output: {port}") or "").strip()
            if new:
                spec["name"] = new
        result = {**item, "inputs": inputs}
        if item.get("role") != ROLE_DISPLAY:
            result["outputs"] = outputs
        return result

    # Room, music and power sections

    _OFF = "['off', 'standby', 'unavailable', 'unknown', '']"

    def _room_section(self, current: dict[str, Any], house: HouseConfig | None) -> dict[Any, Any]:
        room = next((r for r in (house.rooms.values() if house else []) if r.display == current["id"]), None)
        if room is None:
            return {}
        from .graph import reachable_sources

        reachable = reachable_sources(house, room.id)
        options = [SelectOptionDict(value=s, label=house.source_name(s)) for s in reachable]
        hidden = [s for s in reachable if s not in room.sources]
        return {
            vol.Optional("default_source", default=room.default_source or ""): SelectSelector(
                SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
            ),
            vol.Optional("hidden_sources", default=hidden): SelectSelector(
                SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.LIST)
            ),
            vol.Optional("music_takes_tv_off", default=room.music_takes_tv_off): BooleanSelector(),
            vol.Optional("hub_activity_select"): EntitySelector(EntitySelectorConfig(domain="select")),
            vol.Optional("hub_activities", default=list(room.hub_activities)): SelectSelector(
                SelectSelectorConfig(
                    options=self._hub_options(room.hub_activity_select, room.hub_activities),
                    multiple=True,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
        }

    def _hub_options(self, hub: str | None, chosen: list[str]) -> list[str]:
        state = self.hass.states.get(hub) if hub else None
        options = [o for o in ((state.attributes.get("options") if state else None) or []) if o != "Powered Off"]
        return list(dict.fromkeys([*options, *chosen]))

    # Sound mode per input (receivers)

    def _sound_fields(self, item: dict[str, Any]) -> dict[Any, Any]:
        state = self.hass.states.get((item.get("entities") or {}).get("main") or "")
        modes = [str(m) for m in ((state.attributes.get("sound_mode_list") if state else None) or [])]
        by_input = ((item.get("extras") or {}).get("sound_mode") or {}).get("by_input") or {}
        fields: dict[Any, Any] = {}
        for label, port in self._input_labels(item).items():
            if not port:
                continue
            current = by_input.get(port)
            options = list(dict.fromkeys([*modes, *([current] if current else [])]))
            key = vol.Optional(self._display(item, label, port))
            fields[key] = SelectSelector(
                SelectSelectorConfig(options=options, custom_value=True, mode=SelectSelectorMode.DROPDOWN)
            )
        return fields

    def _sound_suggested(self, item: dict[str, Any]) -> dict[str, str]:
        by_input = ((item.get("extras") or {}).get("sound_mode") or {}).get("by_input") or {}
        return {
            self._display(item, label, port): by_input[port]
            for label, port in self._input_labels(item).items()
            if port and by_input.get(port)
        }

    def _apply_sound(self, item: dict[str, Any], answers: dict[str, Any]) -> dict[str, Any]:
        by_input: dict[str, str] = {}
        for label, port in self._input_labels(item).items():
            value = (answers.get(self._display(item, label, port)) or "").strip()
            if port and value:
                by_input[port] = value
        extras = dict(item.get("extras") or {})
        if by_input:
            extras["sound_mode"] = {
                **(extras.get("sound_mode") or {"action": "media_player.select_sound_mode", "field": "sound_mode"}),
                "by_input": by_input,
            }
        else:
            extras.pop("sound_mode", None)
        return {**item, "extras": extras}

    @staticmethod
    def _apply_room(item: dict[str, Any], answers: dict[str, Any], house: HouseConfig | None) -> dict[str, Any]:
        if not answers:
            return item
        room = dict(item.get("room") or {})
        hidden = list(answers.get("hidden_sources") or [])
        if "sources" in room:
            room["sources"] = [s for s in room["sources"] if s not in hidden]
            if house:
                from .graph import reachable_sources

                room_obj = next((r for r in house.rooms.values() if r.display == item["id"]), None)
                if room_obj:
                    for s_id in reachable_sources(house, room_obj.id):
                        if s_id not in hidden and s_id not in room["sources"]:
                            room["sources"].append(s_id)
        room["hidden_sources"] = hidden
        if answers.get("default_source"):
            room["default_source"] = answers["default_source"]
        room["music_takes_tv_off"] = bool(answers.get("music_takes_tv_off"))
        if answers.get("hub_activity_select"):
            room["hub_activity_select"] = answers["hub_activity_select"]
        else:
            room.pop("hub_activity_select", None)
        room["hub_activities"] = [a for a in answers.get("hub_activities") or [] if a]
        return {**item, "room": room}

    @staticmethod
    def _music_players(item: dict[str, Any]) -> list[str]:
        """Players using this receiver: `player` users, and older turn_off-style ones."""
        players: list[str] = []
        for user in item.get("external_users") or []:
            if user.get("player"):
                players.append(user["player"])
                continue
            for action in user.get("on_take") or []:
                target = (action.get("target") or {}).get("entity_id")
                if action.get("action") == "media_player.turn_off" and isinstance(target, str):
                    players.append(target)
        return list(dict.fromkeys(players))

    def _stream_players(self) -> list[str]:
        """Music Assistant's own players (and its players for the receivers): turning
        one off or stopping it stops the shared stream in every room. Only a zone
        player (e.g. Amp Zone Player) belongs under Music on this receiver."""
        return sorted(
            e.entity_id
            for e in er.async_get(self.hass).entities.values()
            if e.domain == "media_player" and e.platform == "music_assistant"
        )

    def _apply_music(self, item: dict[str, Any], players: list[str]) -> dict[str, Any]:
        """Replace the music players; keep other users (e.g. a turntable)."""
        old = set(self._music_players(item))
        kept = [
            u for u in (item.get("external_users") or [])
            if not u.get("player")
            and not any(
                a.get("action") == "media_player.turn_off" and (a.get("target") or {}).get("entity_id") in old
                for a in u.get("on_take") or []
            )
        ]
        users = [{"id": f"music_{slugify(p.split('.', 1)[1])}", "player": p} for p in players]
        return {**item, "external_users": [*users, *kept]}

    @staticmethod
    def _power_monitor(item: dict[str, Any]) -> str | None:
        match = re.match(r"\{\{ (?:states|is_state)\('([a-z_]+\.[a-z0-9_]+)'", (item.get("power") or {}).get("state") or "")
        return match.group(1) if match else None

    @staticmethod
    def _power_control(item: dict[str, Any]) -> str:
        power = item.get("power") or {}
        if power.get("never_power"):
            return "never"
        return power.get("controller", "ha")

    def _power_section(self, item: dict[str, Any]) -> dict[Any, Any]:
        power = item.get("power") or {}
        sofa = next((a for a in power.get("on") or [] if a.get("action") == "remote.send_command"), {})
        fields: dict[Any, Any] = {
            vol.Required("control", default=self._power_control(item)): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value="ha", label="Home Assistant turns it on and off"),
                        SelectOptionDict(value="sofabaton", label="A SofaBaton hub sends its IR power command"),
                        SelectOptionDict(value="none", label="By hand (Home Assistant doesn't)"),
                        SelectOptionDict(value="never", label="Never turned on or off (e.g. a PC)"),
                    ],
                    mode=SelectSelectorMode.LIST,
                )
            ),
            vol.Optional("monitor"): EntitySelector(EntitySelectorConfig()),
            vol.Optional("hub"): EntitySelector(EntitySelectorConfig(domain="remote")),
            vol.Optional("hub_device", default=(sofa.get("data") or {}).get("device", "")): TextSelector(),
            vol.Optional("hub_command", default=(sofa.get("data") or {}).get("command", "")): TextSelector(),
        }
        return fields

    def _apply_power(self, item: dict[str, Any], answers: dict[str, Any]) -> dict[str, Any]:
        if not answers:
            return item
        power = dict(item.get("power") or {})
        control = answers.get("control", "ha")
        power.pop("never_power", None)
        power["controller"] = "ha" if control == "never" else control
        if control == "never":
            power["never_power"] = True
        if control == "sofabaton":
            hub = answers.get("hub")
            data = {"device": answers.get("hub_device", ""), "command": answers.get("hub_command", "")}
            if hub and data["device"] and data["command"]:
                action = {"action": "remote.send_command", "target": {"entity_id": hub}, "data": data}
                power["on"] = [action]
                power["off"] = [action]
        else:
            for key in ("on", "off"):
                if any(a.get("action") == "remote.send_command" for a in power.get(key) or []):
                    power.pop(key, None)
        monitor = answers.get("monitor")
        if monitor:
            power["state"] = "{{ states('%s') not in %s }}" % (monitor, self._OFF)
        elif self._power_monitor(item):
            power.pop("state", None)
        return {**item, "power": power}

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        current = self._current()
        own_id = current["id"]
        items = {i["id"]: i for i in self._house_items()}
        others = [i for i in items.values() if i["id"] != own_id]

        # Inputs: each fed by one of the other devices' outputs.
        input_labels = self._input_labels(current)
        output_choices = [SelectOptionDict(value=NOT_CONNECTED, label="Not connected")]
        for other in others:
            if other.get("role") == ROLE_DISPLAY:
                continue  # a TV is an endpoint: nothing comes out of it
            ports = self._output_ports(other)
            for port in ports:
                output_choices.append(
                    SelectOptionDict(
                        value=self._link_value(other, port, ports), label=self._port_label(other, port)
                    )
                )

        # Outputs: each plugged into one of the other devices' inputs.
        own_ports = [] if current.get("role") == ROLE_DISPLAY else self._output_ports(current)
        input_choices = [SelectOptionDict(value=NOT_CONNECTED, label="Not connected")]
        input_targets: dict[str, tuple[str, str, str | None]] = {}
        for other in others:
            if other.get("role") == "source":
                continue
            for label, port in self._input_labels(other).items():
                value = f"{other['id']}|{label}"
                input_targets[value] = (other["id"], label, port)
                shown = self._display(other, label, port)
                input_choices.append(SelectOptionDict(value=value, label=f"{other['name']} › {shown}"))

        def output_target(port: str) -> str:
            """The input this output is plugged into now."""
            link_values = {own_id, f"{own_id}.{port}"} if len(own_ports) == 1 else {f"{own_id}.{port}"}
            for value, (other_id, _label, other_port) in input_targets.items():
                spec = (items[other_id].get("inputs") or {}).get(other_port or "", {})
                if other_port and spec.get("from") in link_values:
                    return value
            return NOT_CONNECTED

        errors: dict[str, str] = {}
        placeholders = {"error": "", "room": "", "hint": ""}
        try:
            house = self._check(list(items.values()))
            device = house.devices[own_id]
            placeholders["room"] = self._room_text(house, own_id)
        except (ConfigError, KeyError):
            house = None
        if not self._device_input_names(current) and current.get("role") != "source":
            placeholders["hint"] = (
                "This device lists its inputs only while it is on; turn it on to see them all, "
                "or add one by name.\n\n"
            )

        if user_input is not None:
            item = {**current, "name": user_input["name"].strip() or current["name"]}
            item["role"] = user_input["role"]
            if user_input.get("area"):
                item["area"] = user_input["area"]
            else:
                item.pop("area", None)
            ins = user_input.get("inputs") or {}
            for label, port in input_labels.items():
                shown = self._display(current, label, port)
                item = self._set_input(item, label, port, ins.get(shown, NOT_CONNECTED))
            extra = (ins.get("add_input") or "").strip()
            if extra:
                item = self._set_input(item, extra, None, ins.get("add_input_from", NOT_CONNECTED))
            names = user_input.get("names") or {}
            item = self._apply_names(item, names)
            item = self._apply_room(item, user_input.get("room") or {}, house)
            if "music" in user_input:
                item = self._apply_music(item, list((user_input.get("music") or {}).get("players") or []))
            if "sound" in user_input:
                item = self._apply_sound(item, user_input.get("sound") or {})
            item = self._apply_power(item, user_input.get("power") or {})
            changed = {own_id: item}
            outs = user_input.get("outputs") or {}
            for port in own_ports:
                before, after = output_target(port), outs.get(port, NOT_CONNECTED)
                if before == after:
                    continue
                link = self._link_value(current, port, own_ports)
                if before != NOT_CONNECTED:
                    other_id, label, other_port = input_targets[before]
                    other = changed.get(other_id, items[other_id])
                    changed[other_id] = self._set_input(other, label, other_port, NOT_CONNECTED)
                if after != NOT_CONNECTED:
                    other_id, label, _port = input_targets[after]
                    other = changed.get(other_id, items[other_id])
                    port_now = self._input_labels(other).get(label)
                    changed[other_id] = self._set_input(other, label, port_now, link)
            try:
                self._check([changed.get(i, items[i]) for i in items])
            except ConfigError as err:
                errors["base"] = "invalid"
                placeholders["error"] = str(err)
            else:
                entry = self._get_entry()
                for other_id, other in changed.items():
                    if other_id == own_id:
                        continue
                    sub = next(s for s in entry.subentries.values() if s.data.get("id") == other_id)
                    self.hass.config_entries.async_update_subentry(entry, sub, data=other)
                return self.async_update_and_abort(
                    entry, self._get_reconfigure_subentry(), title=item["name"], data=item
                )

        input_fields: dict[Any, Any] = {}
        for label, port in input_labels.items():
            feed = ((current.get("inputs") or {}).get(port or "") or {}).get("from") or NOT_CONNECTED
            shown = self._display(current, label, port)
            input_fields[vol.Required(shown, default=feed)] = self._select(output_choices)
        input_fields[vol.Optional("add_input")] = TextSelector()
        input_fields[vol.Optional("add_input_from", default=NOT_CONNECTED)] = self._select(output_choices)
        output_fields: dict[Any, Any] = {
            vol.Required(port, default=output_target(port)): self._select(input_choices)
            for port in own_ports
        }
        schema: dict[Any, Any] = {
            vol.Required("name", default=current.get("name", "")): TextSelector(),
            vol.Required("role", default=current.get("role", "source")): _role_selector(),
            vol.Optional("area"): AreaSelector(),
        }
        if current.get("role") != "source" or input_labels:
            schema[vol.Required("inputs")] = section(vol.Schema(input_fields), {"collapsed": False})
        if output_fields:
            schema[vol.Required("outputs")] = section(vol.Schema(output_fields), {"collapsed": False})
        room_fields = self._room_section(current, house)
        if room_fields:
            schema[vol.Required("room")] = section(vol.Schema(room_fields), {"collapsed": False})
        if current.get("role") == "processor":
            schema[vol.Required("music")] = section(
                vol.Schema(
                    {
                        vol.Optional("players"): EntitySelector(
                            EntitySelectorConfig(
                                domain="media_player",
                                multiple=True,
                                exclude_entities=self._stream_players(),
                            )
                        )
                    }
                ),
                {"collapsed": True},
            )
            if sound_fields := self._sound_fields(current):
                schema[vol.Required("sound")] = section(vol.Schema(sound_fields), {"collapsed": True})
        schema[vol.Required("power")] = section(vol.Schema(self._power_section(current)), {"collapsed": True})
        name_fields = self._name_fields(current, own_ports)
        if name_fields:
            schema[vol.Required("names")] = section(vol.Schema(name_fields), {"collapsed": True})
        suggested: dict[str, Any] = {"area": current.get("area")} if current.get("area") else {}
        power_suggest: dict[str, Any] = {}
        if monitor := self._power_monitor(current):
            power_suggest["monitor"] = monitor
        sofa = next((a for a in (current.get("power") or {}).get("on") or [] if a.get("action") == "remote.send_command"), None)
        if sofa:
            power_suggest["hub"] = (sofa.get("target") or {}).get("entity_id")
        if power_suggest:
            suggested["power"] = power_suggest
        if current.get("role") == "processor" and (players := self._music_players(current)):
            streams = set(self._stream_players())
            suggested["music"] = {"players": [p for p in players if p not in streams]}
        if current.get("role") == "processor" and (sound := self._sound_suggested(current)):
            suggested["sound"] = sound
        room_cfg = current.get("room") or {}
        if room_cfg.get("hub_activity_select"):
            suggested["room"] = {"hub_activity_select": room_cfg["hub_activity_select"]}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(schema), suggested),
            errors=errors,
            description_placeholders=placeholders,
        )


class ActivityFlow(ConfigSubentryFlow):
    """A multi-room activity: the same source in several rooms, some muted."""

    def _house(self) -> HouseConfig:
        return parse_config(house_dict(self._get_entry()), *area_resolvers(self.hass))

    async def _form(self, step_id: str, user_input: dict[str, Any] | None, current: dict[str, Any] | None):
        errors: dict[str, str] = {}
        placeholders = {"error": ""}
        house = self._house()
        if user_input is not None:
            name = user_input["name"].strip()
            rooms = user_input.get("rooms") or []
            muted = set(user_input.get("muted") or [])
            volumes = user_input.get("volume") or {}
            members = []
            for r in rooms:
                member: dict[str, Any] = {"room": r, "source": user_input["source"], "mute": r in muted}
                level = volumes.get(house.rooms[r].name) if r in house.rooms else None
                if level not in (None, ""):
                    member["volume"] = round(float(level) / 100, 2)
                members.append(member)
            item = {
                "id": (current or {}).get("id") or slugify(name) or "activity",
                "name": name,
                "off_together": bool(user_input.get("off_together", True)),
                "members": members,
            }
            data = house_dict(self._get_entry())
            data["activities"] = [a for a in data["activities"] if a.get("id") != item["id"]] + [item]
            try:
                if len(rooms) < 2:
                    raise ConfigError("Pick at least two rooms")
                parse_config(data, *area_resolvers(self.hass))
            except ConfigError as err:
                errors["base"] = "invalid"
                placeholders["error"] = str(err)
            else:
                if current is None:
                    return self.async_create_entry(title=name, data=item, unique_id=f"activity_{item['id']}")
                return self.async_update_and_abort(
                    self._get_entry(), self._get_reconfigure_subentry(), title=name, data=item
                )
        room_options = [SelectOptionDict(value=r.id, label=r.name) for r in house.rooms.values()]
        source_ids = list(dict.fromkeys(s for r in house.rooms.values() for s in r.sources))
        source_options = [SelectOptionDict(value=s, label=house.source_name(s)) for s in source_ids]
        members = (current or {}).get("members") or []
        volume_fields = {
            vol.Optional(r.name): NumberSelector(
                NumberSelectorConfig(min=0, max=100, step=1, unit_of_measurement="%", mode=NumberSelectorMode.BOX)
            )
            for r in house.rooms.values()
        }
        volume_now = {
            house.rooms[m["room"]].name: round(m["volume"] * 100)
            for m in members
            if m.get("volume") is not None and m["room"] in house.rooms
        }
        schema = vol.Schema(
            {
                vol.Required("name", default=(current or {}).get("name", "")): TextSelector(),
                vol.Required("source", default=(members[0]["source"] if members else vol.UNDEFINED)): SelectSelector(
                    SelectSelectorConfig(options=source_options, mode=SelectSelectorMode.DROPDOWN)
                ),
                vol.Required("rooms", default=[m["room"] for m in members]): SelectSelector(
                    SelectSelectorConfig(options=room_options, multiple=True, mode=SelectSelectorMode.LIST)
                ),
                vol.Optional("muted", default=[m["room"] for m in members if m.get("mute")]): SelectSelector(
                    SelectSelectorConfig(options=room_options, multiple=True, mode=SelectSelectorMode.LIST)
                ),
                vol.Optional("off_together", default=(current or {}).get("off_together", True)): BooleanSelector(),
                vol.Optional("volume"): section(vol.Schema(volume_fields), {"collapsed": not volume_now}),
            }
        )
        schema = self.add_suggested_values_to_schema(schema, {"volume": volume_now})
        return self.async_show_form(
            step_id=step_id, data_schema=schema, errors=errors, description_placeholders=placeholders
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._form("user", user_input, None)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._form("reconfigure", user_input, dict(self._get_reconfigure_subentry().data))
