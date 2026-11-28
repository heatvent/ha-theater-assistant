"""The house config as config subentries: one per device. Rooms are worked out.

Activities live in the entry's options. A 1.0 entry (device and room
subentries) is migrated by folding each room into its display's `room`.
"""

from __future__ import annotations

import json
from types import MappingProxyType
from typing import Any

import yaml

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import OPT_ACTIVITIES, SUBENTRY_ACTIVITY, SUBENTRY_DEVICE, SUBENTRY_ROOM
from .model import HouseConfig, parse_config


def house_dict(entry: ConfigEntry) -> dict[str, Any]:
    """The YAML-shaped config from the entry's subentries and options."""
    devices = [dict(s.data) for s in entry.subentries.values() if s.subentry_type == SUBENTRY_DEVICE]
    # A 1.0 entry not migrated yet still has room subentries.
    rooms = [dict(s.data) for s in entry.subentries.values() if s.subentry_type == SUBENTRY_ROOM]
    return {
        "devices": devices,
        "rooms": rooms,
        "activities": [
            *entry.options.get(OPT_ACTIVITIES, []),
            *(dict(s.data) for s in entry.subentries.values() if s.subentry_type == SUBENTRY_ACTIVITY),
        ],
    }


def fingerprint(entry: ConfigEntry) -> str:
    return json.dumps(house_dict(entry), sort_keys=True, default=str)


def load_yaml(text: str) -> dict[str, Any]:
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ValueError("The config must be a mapping with devices (or equipment) and activities")
    return data


def fold_rooms(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Devices (equipment) with any `rooms:` folded into their display's `room`."""
    devices = [dict(d) for d in [*(raw.get("equipment") or []), *(raw.get("devices") or [])]]
    by_id = {d.get("id"): d for d in devices}
    for room in raw.get("rooms") or []:
        display = by_id.get(room.get("display"))
        if display is None:
            continue  # parse_config reports it
        override = {"id": room["id"]}
        for key in ("name", "audio", "sources", "default_source"):
            if room.get(key):
                override[key] = room[key]
        display["room"] = {**override, **(display.get("room") or {})}
    return devices


def area_resolvers(hass: HomeAssistant):
    """Functions giving a device's HA area, and an area's name."""
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    areas = ar.async_get(hass)

    def area_of(item: dict[str, Any]) -> str | None:
        if item.get("ha_device") and (device := devices.async_get(item["ha_device"])):
            return device.area_id
        ents = item.get("entities") or {}
        for key in ("main", "power"):
            entity_id = ents.get(key)
            entry = entities.async_get(entity_id) if entity_id else None
            if entry is None:
                continue
            if entry.area_id:
                return entry.area_id
            if entry.device_id and (device := devices.async_get(entry.device_id)):
                return device.area_id
        return None

    def area_name(area_id: str) -> str | None:
        area = areas.async_get_area(area_id)
        return area.name if area else None

    return area_of, area_name


def parse_entry(hass: HomeAssistant, entry: ConfigEntry) -> HouseConfig:
    area_of, area_name = area_resolvers(hass)
    return parse_config(house_dict(entry), area_of, area_name)


def import_config(hass: HomeAssistant, entry: ConfigEntry, raw: dict[str, Any]) -> HouseConfig:
    """Validate, then replace every device. Raises ConfigError, changing nothing."""
    area_of, area_name = area_resolvers(hass)
    house = parse_config(raw, area_of, area_name)  # validate before touching anything
    devices = fold_rooms(raw)
    # Update devices in place (same subentry, so their room entities stay put),
    # add new ones, and remove the ones no longer in the config.
    existing = {
        s.unique_id: s for s in entry.subentries.values() if s.subentry_type != SUBENTRY_ACTIVITY
    }
    wanted = {f"device_{item['id']}": item for item in devices}
    for unique_id, subentry in existing.items():
        if unique_id not in wanted:
            hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
    for unique_id, item in wanted.items():
        if unique_id in existing:
            hass.config_entries.async_update_subentry(
                entry, existing[unique_id], data=MappingProxyType(item)
            )
        else:
            hass.config_entries.async_add_subentry(
                entry,
                ConfigSubentry(
                    data=MappingProxyType(item),
                    subentry_type=SUBENTRY_DEVICE,
                    title=item["name"],
                    unique_id=unique_id,
                ),
            )
    # Activities: one entry each, updated in place like the devices.
    have = {s.unique_id: s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_ACTIVITY}
    want = {f"activity_{item['id']}": item for item in raw.get("activities") or []}
    for unique_id, subentry in have.items():
        if unique_id not in want:
            hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
    for unique_id, item in want.items():
        if unique_id in have:
            hass.config_entries.async_update_subentry(
                entry, have[unique_id], data=MappingProxyType(dict(item)), title=item["name"]
            )
        else:
            hass.config_entries.async_add_subentry(
                entry,
                ConfigSubentry(
                    data=MappingProxyType(dict(item)),
                    subentry_type=SUBENTRY_ACTIVITY,
                    title=item["name"],
                    unique_id=unique_id,
                ),
            )
    if OPT_ACTIVITIES in entry.options:
        hass.config_entries.async_update_entry(
            entry, options={k: v for k, v in entry.options.items() if k != OPT_ACTIVITIES}
        )
    return house


def migrate_1_to_2(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Fold each room subentry into its display device's `room`, then drop it."""
    by_device = {
        s.data.get("id"): s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_DEVICE
    }
    for subentry in [s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_ROOM]:
        room = dict(subentry.data)
        display = by_device.get(room.get("display"))
        if display is not None:
            override = {"id": room["id"]}
            for key in ("name", "audio", "sources", "default_source"):
                if room.get(key):
                    override[key] = room[key]
            data = {**display.data, "room": {**override, **(display.data.get("room") or {})}}
            hass.config_entries.async_update_subentry(entry, display, data=data)
        hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
