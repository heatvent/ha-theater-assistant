"""The house config as config subentries (one per device, one per room) plus options."""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

import yaml

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant

from .const import OPT_ACTIVITIES, SUBENTRY_DEVICE, SUBENTRY_ROOM
from .model import HouseConfig, parse_config


def house_dict(entry: ConfigEntry) -> dict[str, Any]:
    """The YAML-shaped config from the entry's subentries and options."""
    devices = [dict(s.data) for s in entry.subentries.values() if s.subentry_type == SUBENTRY_DEVICE]
    rooms = [dict(s.data) for s in entry.subentries.values() if s.subentry_type == SUBENTRY_ROOM]
    return {
        "devices": devices,
        "rooms": rooms,
        "activities": list(entry.options.get(OPT_ACTIVITIES, [])),
    }


def load_yaml(text: str) -> dict[str, Any]:
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ValueError("The config must be a mapping with devices, rooms and activities")
    return data


def import_config(hass: HomeAssistant, entry: ConfigEntry, raw: dict[str, Any]) -> HouseConfig:
    """Validate, then replace every device and room. Raises ConfigError, changing nothing."""
    house = parse_config(raw)  # validate before touching anything
    for subentry_id in list(entry.subentries):
        hass.config_entries.async_remove_subentry(entry, subentry_id)
    for item in raw.get("devices") or []:
        hass.config_entries.async_add_subentry(
            entry,
            ConfigSubentry(
                data=MappingProxyType(dict(item)),
                subentry_type=SUBENTRY_DEVICE,
                title=item["name"],
                unique_id=f"device_{item['id']}",
            ),
        )
    for item in raw.get("rooms") or []:
        hass.config_entries.async_add_subentry(
            entry,
            ConfigSubentry(
                data=MappingProxyType(dict(item)),
                subentry_type=SUBENTRY_ROOM,
                title=item["name"],
                unique_id=f"room_{item['id']}",
            ),
        )
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, OPT_ACTIVITIES: list(raw.get("activities") or [])},
    )
    return house
