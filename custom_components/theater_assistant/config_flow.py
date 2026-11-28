"""Config flow: one entry per house; each controlled device is a subentry.

Adding a device: pick the HA device and what kind it is.
A device's settings are one page: name, what it is, room (HA area), then its
inputs (each fed by another device's output) and outputs (each plugged into
another device's input). A cable can be set from either end.
"""

from __future__ import annotations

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
    DeviceSelector,
    DeviceSelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
from homeassistant.util import slugify

from .const import DOMAIN, ROLE_DISPLAY, ROLES, SUBENTRY_DEVICE
from .graph import make_plan
from .model import ConfigError, HouseConfig, parse_config
from .store import area_resolvers, house_dict

NOT_CONNECTED = "__none__"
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
        return {SUBENTRY_DEVICE: DeviceFlow}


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

    def _entities_of(self, device_id: str) -> dict[str, str]:
        """The HA device's main entity (and remote, if any)."""
        entries = er.async_entries_for_device(er.async_get(self.hass), device_id)
        by_domain: dict[str, list[str]] = {}
        for entry in entries:
            if entry.disabled_by is None:
                by_domain.setdefault(entry.domain, []).append(entry.entity_id)
        entities: dict[str, str] = {}
        for domain in _MAIN_DOMAINS:
            if by_domain.get(domain):
                entities["main"] = sorted(by_domain[domain])[0]
                break
        if by_domain.get("remote"):
            entities["remote"] = sorted(by_domain["remote"])[0]
        return entities

    # Add

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"error": ""}
        if user_input is not None:
            device_id = user_input.get("ha_device")
            name = (user_input.get("name") or "").strip()
            device = dr.async_get(self.hass).async_get(device_id) if device_id else None
            if device is None and not name:
                errors["base"] = "need_device_or_name"
            elif device is None and not user_input.get("area"):
                errors["area"] = "need_area"
            else:
                name = name or device.name_by_user or device.name or "Device"
                items = self._house_items()
                taken = {i.get("id") for i in items}
                base = slugify(name) or "device"
                item_id, n = base, 2
                while item_id in taken:
                    item_id, n = f"{base}_{n}", n + 1
                item: dict[str, Any] = {"id": item_id, "name": name, "role": user_input["role"]}
                if device is not None:
                    item["ha_device"] = device.id
                    item["entities"] = self._entities_of(device.id)
                    if not item["entities"]:
                        errors["ha_device"] = "no_entities"
                else:
                    item["label"] = True
                    item["power"] = {"never_power": True}
                if user_input.get("area"):
                    item["area"] = user_input["area"]
                if not errors:
                    try:
                        self._check([*items, item])
                    except ConfigError as err:
                        errors["base"] = "invalid"
                        placeholders["error"] = str(err)
                    else:
                        return self.async_create_entry(
                            title=name, data=item, unique_id=f"device_{item_id}"
                        )
        schema = vol.Schema(
            {
                vol.Optional("ha_device"): DeviceSelector(DeviceSelectorConfig()),
                vol.Optional("name"): TextSelector(),
                vol.Required("role", default="source"): _role_selector(),
                vol.Optional("area"): AreaSelector(),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
            description_placeholders=placeholders,
        )

    # Settings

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
        return [n for n in dict.fromkeys(names) if n]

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
        return item["name"] if len(ports) == 1 else f"{item['name']} › {port.replace('_', ' ')}"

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
                input_choices.append(SelectOptionDict(value=value, label=f"{other['name']} › {label}"))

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
                item = self._set_input(item, label, port, ins.get(label, NOT_CONNECTED))
            extra = (ins.get("add_input") or "").strip()
            if extra:
                item = self._set_input(item, extra, None, ins.get("add_input_from", NOT_CONNECTED))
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
            input_fields[vol.Required(label, default=feed)] = self._select(output_choices)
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
        suggested = {"area": current.get("area")} if current.get("area") else {}
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(schema), suggested),
            errors=errors,
            description_placeholders=placeholders,
        )
