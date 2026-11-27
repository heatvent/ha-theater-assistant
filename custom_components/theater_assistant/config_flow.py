"""Config flow: one entry per house; each controlled device is a subentry.

Adding a device: pick the HA device and what kind it is.
A device's settings (Reconfigure) are a menu:
- Room & name: the room comes from the device's HA area;
- Connections: for each of its inputs, which other device feeds it.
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

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        return self.async_show_menu(step_id="reconfigure", menu_options=["basics", "connections"])

    def _current(self) -> dict[str, Any]:
        return dict(self._get_reconfigure_subentry().data)

    def _save(self, item: dict[str, Any]) -> SubentryFlowResult:
        return self.async_update_and_abort(
            self._get_entry(), self._get_reconfigure_subentry(), title=item["name"], data=item
        )

    def _replace(self, item: dict[str, Any]) -> list[dict[str, Any]]:
        return [item if i.get("id") == item["id"] else i for i in self._house_items()]

    def _room_text(self, house: HouseConfig, device_id: str) -> str:
        """For a display: its room and how each source gets there."""
        room = next((r for r in house.rooms.values() if r.display == device_id), None)
        if room is None:
            return ""
        lines = [f"Room: {room.name}. Sources:"]
        for source in room.sources:
            plan = make_plan(house, room.id, source)
            path = " → ".join(house.devices[h.device].name for h in reversed(plan.hops))
            lines.append(f"- {house.source_name(source)}: {path}")
        return "\n".join(lines)

    async def async_step_basics(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        current = self._current()
        errors: dict[str, str] = {}
        placeholders = {"error": "", "room": "", "area": ""}
        try:
            house = self._check(self._house_items())
            device = house.devices[current["id"]]
            placeholders["area"] = self._area_label(device.area)
            placeholders["room"] = self._room_text(house, current["id"])
        except (ConfigError, KeyError):
            house = None
        if user_input is not None:
            item = {**current, "name": user_input["name"].strip() or current["name"]}
            item["role"] = user_input["role"]
            if user_input.get("area"):
                item["area"] = user_input["area"]
            else:
                item.pop("area", None)
            try:
                self._check(self._replace(item))
            except ConfigError as err:
                errors["base"] = "invalid"
                placeholders["error"] = str(err)
            else:
                return self._save(item)
        schema = vol.Schema(
            {
                vol.Required("name", default=current.get("name", "")): TextSelector(),
                vol.Required("role", default=current.get("role", "source")): _role_selector(),
                vol.Optional("area"): AreaSelector(),
            }
        )
        suggested = {"area": current.get("area")} if current.get("area") else {}
        return self.async_show_form(
            step_id="basics",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders=placeholders,
        )

    @staticmethod
    def _matches(spec: dict[str, Any], label: str) -> bool:
        wanted = spec.get("option") or spec.get("source") or ""
        if label == wanted or label in (spec.get("aliases") or []):
            return True
        return spec.get("match") == "contains" and bool(wanted) and wanted.casefold() in label.casefold()

    def _input_labels(
        self, current: dict[str, Any], inputs: dict[str, dict[str, Any]]
    ) -> dict[str, str | None]:
        """Each input as the device names it -> the configured port for it (or None)."""
        labels: dict[str, str | None] = {}
        for name in self._device_input_names(current):
            port = next((p for p, spec in inputs.items() if self._matches(spec, name)), None)
            if port is not None and port in labels.values():
                port = None  # already shown under another name
            labels[name] = port
        for port, spec in inputs.items():
            if port not in labels.values():
                labels[spec.get("option") or spec.get("source") or port] = port
        return labels

    def _device_input_names(self, current: dict[str, Any]) -> list[str]:
        """What this device calls its inputs: its source list or matrix select options."""
        names: list[str] = []
        entities = current.get("entities") or {}
        outputs = current.get("outputs")
        if isinstance(outputs, dict):
            for spec in outputs.values():
                state = self.hass.states.get(spec.get("select") or "")
                if state is not None:
                    names.extend(state.attributes.get("options") or [])
        main = entities.get("main") or entities.get("power")
        state = self.hass.states.get(main) if main else None
        if state is not None and state.domain == "media_player":
            names.extend(state.attributes.get("source_list") or [])
        return [n for n in dict.fromkeys(names) if n]

    def _output_options(self, house_items: list[dict[str, Any]], own_id: str) -> list[SelectOptionDict]:
        options = [SelectOptionDict(value=NOT_CONNECTED, label="Not connected")]
        for item in house_items:
            if item.get("id") == own_id:
                continue
            outputs = item.get("outputs") or ["out"]
            ports = list(outputs) if isinstance(outputs, (list, dict)) else ["out"]
            for port in ports:
                label = item["name"] if len(ports) == 1 else f"{item['name']} › {port.replace('_', ' ')}"
                value = item["id"] if len(ports) == 1 else f"{item['id']}.{port}"
                options.append(SelectOptionDict(value=value, label=label))
        return options

    def _feeds_text(self, house: HouseConfig | None, device_id: str) -> str:
        if house is None:
            return ""
        lines = []
        for other in house.devices.values():
            for port, link in other.feeds.items():
                if link.device == device_id:
                    spec = other.inputs[port]
                    lines.append(f"- {other.name} ({spec.get('source') or spec.get('option') or port})")
        return ("This device feeds:\n" + "\n".join(lines)) if lines else ""

    async def async_step_connections(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        current = self._current()
        items = self._house_items()
        is_matrix = isinstance(current.get("outputs"), dict) and any(
            (o or {}).get("select") for o in current["outputs"].values()
        )
        inputs: dict[str, dict[str, Any]] = {
            port: dict(spec) for port, spec in (current.get("inputs") or {}).items()
        }
        by_name = self._input_labels(current, inputs)
        names = list(by_name)
        errors: dict[str, str] = {}
        try:
            house = self._check(items)
        except ConfigError:
            house = None
        placeholders = {
            "error": "",
            "feeds": self._feeds_text(house, current["id"]),
            "hint": "" if names else "No inputs are listed yet: turn the device on once, or type one below.",
        }
        if user_input is not None:
            extra = (user_input.get("new_input") or "").strip()
            chosen = {name: user_input.get(name, NOT_CONNECTED) for name in names}
            if extra:
                chosen[extra] = user_input.get("new_input_from", NOT_CONNECTED)
            for name, feed in chosen.items():
                port = by_name.get(name)
                if feed == NOT_CONNECTED:
                    if port is not None:
                        inputs[port].pop("from", None)
                        if set(inputs[port]) <= {"source", "option", "match", "name"}:
                            del inputs[port]
                    continue
                if port is None:
                    port = slugify(name) or "input"
                    while port in inputs:
                        port += "_x"
                    inputs[port] = {"option": name} if is_matrix else {"source": name}
                inputs[port]["from"] = feed
            item = {**current, "inputs": inputs}
            try:
                self._check(self._replace(item))
            except ConfigError as err:
                errors["base"] = "invalid"
                placeholders["error"] = str(err)
            else:
                return self._save(item)
        options = self._output_options(items, current["id"])
        fields: dict[Any, Any] = {}
        for name in names:
            port = by_name.get(name)
            default = (inputs.get(port) or {}).get("from") if port else None
            fields[vol.Required(name, default=default or NOT_CONNECTED)] = SelectSelector(
                SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
            )
        fields[vol.Optional("new_input")] = TextSelector()
        fields[vol.Optional("new_input_from", default=NOT_CONNECTED)] = SelectSelector(
            SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
        )
        return self.async_show_form(
            step_id="connections",
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders=placeholders,
        )
