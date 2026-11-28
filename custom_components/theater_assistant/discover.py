"""What Home Assistant knows about a device: model, inputs, outputs, and a guess at its role.

- A media player's `source_list` is its inputs (a Sony TV reports it only while on).
- A matrix (e.g. gofanco) has one select per output, whose options are its inputs.
- Integrations don't report physical outputs otherwise, so one "HDMI out" is assumed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .memory import memory

# What a device usually is, by the integration it comes from.
ROLE_BY_INTEGRATION = {
    "braviatv": "display",
    "samsungtv": "display",
    "webostv": "display",
    "philips_js": "display",
    "vizio": "display",
    "songpal": "processor",
    "denonavr": "processor",
    "yamaha": "processor",
    "yamaha_musiccast": "processor",
    "onkyo": "processor",
    "anthemav": "processor",
    "marantz": "processor",
    "androidtv": "source",
    "androidtv_remote": "source",
    "apple_tv": "source",
    "roku": "source",
    "sony_bluray": "source",
    "xbox": "source",
    "playstation_network": "source",
    "kodi": "source",
    "nvidia_shield": "source",
    "gofanco_matrix": "switch",
}


@dataclass
class Found:
    ha_device_id: str
    name: str
    manufacturer: str | None
    model: str | None
    area: str | None
    entities: dict[str, str]
    role: str
    inputs: list[str] = field(default_factory=list)
    outputs: dict[str, dict[str, Any]] = field(default_factory=dict)  # port -> {select?, name}
    matrix: bool = False

    @property
    def main(self) -> str | None:
        return self.entities.get("main") or self.entities.get("power")


def _output_port(entity_id: str, n: int) -> str:
    match = re.search(r"output_?(\d+)", entity_id)
    return f"out_{match.group(1)}" if match else f"out_{n}"


def discover(hass: HomeAssistant, device_id: str) -> Found | None:
    device = dr.async_get(hass).async_get(device_id)
    if device is None:
        return None
    entries = [
        e
        for e in er.async_entries_for_device(er.async_get(hass), device_id)
        if e.disabled_by is None
    ]
    by_domain: dict[str, list[er.RegistryEntry]] = {}
    for entry in entries:
        by_domain.setdefault(entry.domain, []).append(entry)

    found = Found(
        ha_device_id=device_id,
        name=device.name_by_user or device.name or "Device",
        manufacturer=device.manufacturer,
        model=device.model,
        area=device.area_id,
        entities={},
        role="source",
    )

    # A matrix: several selects with the same options, one per output.
    selects = []
    for entry in sorted(by_domain.get("select", []), key=lambda e: e.entity_id):
        state = hass.states.get(entry.entity_id)
        options = list(state.attributes.get("options") or []) if state else []
        if len(options) >= 2:
            selects.append((entry.entity_id, options))
    groups: dict[tuple[str, ...], list[str]] = {}
    for entity_id, options in selects:
        groups.setdefault(tuple(options), []).append(entity_id)
    matrix_group = max(groups.items(), key=lambda kv: len(kv[1]), default=(None, []))
    if matrix_group[0] and len(matrix_group[1]) >= 2:
        found.matrix = True
        found.role = "switch"
        found.inputs = list(matrix_group[0])
        for n, entity_id in enumerate(matrix_group[1], start=1):
            port = _output_port(entity_id, n)
            found.outputs[port] = {"select": entity_id, "name": port.replace("_", " ").replace("out", "Out")}
        switches = sorted(e.entity_id for e in by_domain.get("switch", []))
        power = next((s for s in switches if "power" in s), switches[0] if switches else None)
        if power:
            found.entities["power"] = power
        return found

    players = sorted(e.entity_id for e in by_domain.get("media_player", []))
    if players:
        found.entities["main"] = players[0]
    elif by_domain.get("switch"):
        found.entities["main"] = sorted(e.entity_id for e in by_domain["switch"])[0]
    if by_domain.get("remote"):
        found.entities["remote"] = sorted(e.entity_id for e in by_domain["remote"])[0]

    state = hass.states.get(found.entities.get("main", ""))
    attrs = state.attributes if state else {}
    entry = hass.config_entries.async_get_entry(device.config_entry_id or "")
    by_integration = ROLE_BY_INTEGRATION.get(entry.domain if entry else "")
    device_class = attrs.get("device_class") or next(
        (e.device_class or e.original_device_class for e in by_domain.get("media_player", [])), None
    )
    sources = list(attrs.get("source_list") or []) or memory(hass).get(found.entities.get("main"))
    if by_integration:
        found.role = by_integration
    elif device_class == "tv":
        found.role = "display"
    elif device_class == "receiver" or attrs.get("sound_mode_list"):
        found.role = "processor"
    if found.role in ("display", "processor"):
        found.inputs = sources
    if found.role != "display":
        found.outputs = {"out": {"name": "HDMI out"}}
    return found


def needs_power_on(hass: HomeAssistant, found: Found) -> bool:
    """A TV or receiver whose inputs we don't know yet, and that is off."""
    if found.matrix or found.inputs or found.role not in ("display", "processor"):
        return False
    state = hass.states.get(found.main or "")
    return state is not None and state.domain == "media_player" and state.state in ("off", "standby")
