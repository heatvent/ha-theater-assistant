"""Repairs notices: things in the setup that need a look. Recomputed on every load."""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.start import async_at_started

from .const import DOMAIN, ROLE_DISPLAY
from .model import HouseConfig

ISSUES = ("device_without_area", "missing_entity", "display_without_area", "unconnected_input")


def _set(hass: HomeAssistant, key: str, items: list[str], severity=ir.IssueSeverity.WARNING) -> None:
    if items:
        ir.async_create_issue(
            hass,
            DOMAIN,
            key,
            is_fixable=False,
            severity=severity,
            translation_key=key,
            translation_placeholders={"items": "\n".join(f"- {i}" for i in items)},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, key)


@callback
def async_check(hass: HomeAssistant, house: HouseConfig) -> None:
    """Create or clear each notice. Entity checks wait until HA has started."""
    _set(
        hass,
        "device_without_area",
        [d.name for d in house.devices.values() if not d.area and d.role != ROLE_DISPLAY],
    )
    _set(
        hass,
        "display_without_area",
        [
            d.name
            for d in house.devices.values()
            if d.role == ROLE_DISPLAY and not d.area and not d.room.get("id") and not d.room.get("not_a_room")
        ],
    )
    unconnected = [
        f"{d.name}: {spec.get('name') or spec.get('source') or spec.get('option') or port}"
        for d in house.devices.values()
        for port, spec in d.inputs.items()
        if not spec.get("from")
    ]
    _set(hass, "unconnected_input", unconnected)

    @callback
    def check_entities(_hass: HomeAssistant) -> None:
        missing = []
        for device in house.devices.values():
            for role, entity_id in device.entities.items():
                if "." in entity_id and hass.states.get(entity_id) is None:
                    missing.append(f"{device.name}: {entity_id} ({role})")
            for spec in device.outputs.values():
                if (select := (spec or {}).get("select")) and hass.states.get(select) is None:
                    missing.append(f"{device.name}: {select}")
        _set(hass, "missing_entity", missing, ir.IssueSeverity.ERROR)

    async_at_started(hass, check_entities)


@callback
def async_clear(hass: HomeAssistant) -> None:
    for key in ISSUES:
        ir.async_delete_issue(hass, DOMAIN, key)
