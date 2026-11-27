"""Theater Assistant: rooms, AV devices and the cables between them."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    callback,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .engine import Engine
from .model import ConfigError, HouseConfig, parse_config
from .store import house_dict, import_config, load_yaml

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.MEDIA_PLAYER, Platform.SELECT, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type TheaterConfigEntry = ConfigEntry[Engine]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    _register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: TheaterConfigEntry) -> bool:
    try:
        house = parse_config(house_dict(entry))
    except ConfigError as err:
        _LOGGER.error("Theater Assistant config is not usable: %s", err)
        ir.async_create_issue(
            hass,
            DOMAIN,
            "config_error",
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="config_error",
            translation_placeholders={"error": str(err)},
        )
        house = HouseConfig({}, {}, {})
    else:
        ir.async_delete_issue(hass, DOMAIN, "config_error")
        for warning in house.warnings:
            _LOGGER.warning("Theater Assistant: %s", warning)
    engine = Engine(hass, house)
    entry.runtime_data = engine
    engine.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


# An import adds every device and room one by one; reload once, after the last.
RELOAD_DELAY = 1.0


async def _async_reload(hass: HomeAssistant, entry: TheaterConfigEntry) -> None:
    pending = hass.data.setdefault(DOMAIN, {})
    if handle := pending.pop(entry.entry_id, None):
        handle()

    @callback
    def reload(_now: Any) -> None:
        pending.pop(entry.entry_id, None)
        hass.config_entries.async_schedule_reload(entry.entry_id)

    pending[entry.entry_id] = async_call_later(hass, RELOAD_DELAY, reload)


async def async_unload_entry(hass: HomeAssistant, entry: TheaterConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    await entry.runtime_data.async_stop()
    return unloaded


# Actions


def _engine(hass: HomeAssistant) -> tuple[TheaterConfigEntry, Engine]:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError("Theater Assistant is not set up")
    return entries[0], entries[0].runtime_data


def _room_id(engine: Engine, value: str) -> str:
    for room in engine.house.rooms.values():
        if value in (room.id, room.name) or value.casefold() == room.name.casefold():
            return room.id
    raise ServiceValidationError(f"Unknown room {value!r}")


def _source_id(engine: Engine, room_id: str, value: str) -> str:
    for source in engine.house.rooms[room_id].sources:
        device = engine.house.devices[source]
        if value in (device.id, device.name) or value.casefold() == device.name.casefold():
            return source
    raise ServiceValidationError(f"{value!r} is not a source of {room_id}")


def _register_services(hass: HomeAssistant) -> None:
    async def watch(call: ServiceCall) -> ServiceResponse:
        _, engine = _engine(hass)
        room = _room_id(engine, call.data["room"])
        source = _source_id(engine, room, call.data["source"])
        run = await engine.async_watch(room, source, mute=call.data.get("mute", False))
        return run.as_dict() if call.return_response else None

    async def room_off(call: ServiceCall) -> ServiceResponse:
        _, engine = _engine(hass)
        run = await engine.async_room_off(_room_id(engine, call.data["room"]))
        return run.as_dict() if call.return_response else None

    async def activity(call: ServiceCall) -> None:
        _, engine = _engine(hass)
        activity = engine.house.activities.get(call.data["activity"])
        if activity is None:
            raise ServiceValidationError(f"Unknown activity {call.data['activity']!r}")
        results = await asyncio.gather(
            *(
                engine.async_watch(m["room"], m["source"], mute=m["mute"])
                for m in activity.members
            ),
            return_exceptions=True,
        )
        errors = [str(r) for r in results if isinstance(r, Exception)]
        if errors:
            raise HomeAssistantError("; ".join(errors))

    async def all_off(call: ServiceCall) -> None:
        _, engine = _engine(hass)
        rooms = [r for r in engine.house.rooms if engine.trace(r).on]
        # Mark them all stopping first, so none keeps another's equipment on.
        engine.stopping.update(rooms)
        await asyncio.gather(*(engine.async_room_off(r) for r in rooms))

    async def release(call: ServiceCall) -> ServiceResponse:
        _, engine = _engine(hass)
        run = await engine.async_release(call.data["device"])
        return run.as_dict() if call.return_response else None

    async def plan(call: ServiceCall) -> ServiceResponse:
        _, engine = _engine(hass)
        room = _room_id(engine, call.data["room"])
        source = _source_id(engine, room, call.data["source"])
        return engine.plan(room, source).as_dict(engine.house)

    async def do_import(call: ServiceCall) -> ServiceResponse:
        entry, _ = _engine(hass)
        raw: Any = call.data.get("config")
        if raw is None:
            try:
                raw = load_yaml(call.data.get("yaml", ""))
            except ValueError as err:
                raise ServiceValidationError(str(err)) from err
        try:
            house = import_config(hass, entry, raw)
        except ConfigError as err:
            raise ServiceValidationError(f"Not imported: {err}") from err
        return {
            "devices": len(house.devices),
            "rooms": len(house.rooms),
            "activities": len(house.activities),
            "warnings": house.warnings,
        }

    room_schema = vol.Schema({vol.Required("room"): cv.string})
    hass.services.async_register(
        DOMAIN,
        "watch",
        watch,
        schema=vol.Schema(
            {
                vol.Required("room"): cv.string,
                vol.Required("source"): cv.string,
                vol.Optional("mute", default=False): cv.boolean,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "room_off", room_off, schema=room_schema, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(
        DOMAIN, "activity", activity, schema=vol.Schema({vol.Required("activity"): cv.string})
    )
    hass.services.async_register(DOMAIN, "all_off", all_off)
    hass.services.async_register(
        DOMAIN,
        "release",
        release,
        schema=vol.Schema({vol.Required("device"): cv.string}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "plan",
        plan,
        schema=vol.Schema({vol.Required("room"): cv.string, vol.Required("source"): cv.string}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "import_config",
        do_import,
        schema=vol.Schema(
            vol.All(
                {vol.Optional("config"): dict, vol.Optional("yaml"): cv.string},
                cv.has_at_least_one_key("config", "yaml"),
            )
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
