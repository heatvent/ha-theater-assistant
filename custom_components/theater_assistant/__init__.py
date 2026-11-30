"""Theater Assistant: rooms, AV devices and the cables between them."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import voluptuous as vol
import yaml

from types import MappingProxyType

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    callback,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from aiohttp import web

from homeassistant.components import webhook
from homeassistant.helpers.network import NoURLAvailableError, get_url

from . import hub as bridge
from .const import DOMAIN, OPT_ACTIVITIES, OPT_REMOTES, SUBENTRY_ACTIVITY
from .engine import Engine
from .memory import async_setup_memory
from .repairs import async_check as async_check_repairs
from .panel import async_register_panel, async_remove_panel
from .websocket import async_register as async_register_ws
from .model import ConfigError, HouseConfig
from .store import (
    fingerprint,
    house_dict,
    import_config,
    load_yaml,
    migrate_1_to_2,
    parse_entry,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.MEDIA_PLAYER, Platform.REMOTE, Platform.SELECT, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type TheaterConfigEntry = ConfigEntry[Engine]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    await async_setup_memory(hass)
    _register_services(hass)
    async_register_ws(hass)
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: TheaterConfigEntry) -> bool:
    """1 → 2: rooms are no longer subentries; each folds into its display."""
    if entry.version == 1:
        migrate_1_to_2(hass, entry)
        hass.config_entries.async_update_entry(entry, version=2)
        _LOGGER.info("Theater Assistant: rooms moved onto their displays")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: TheaterConfigEntry) -> bool:
    _move_activities(hass, entry)
    try:
        house = parse_entry(hass, entry)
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
    async_check_repairs(hass, house)
    engine = Engine(hass, house)
    engine.fingerprint = fingerprint(entry)
    by_device = {s.data.get("id"): s.subentry_id for s in entry.subentries.values()}
    engine.room_subentry = {
        room.id: by_device.get(room.display) for room in house.rooms.values()
    }
    entry.runtime_data = engine
    engine.remotes = {r["id"]: dict(r) for r in entry.options.get(OPT_REMOTES) or []}
    webhook.async_register(
        hass,
        DOMAIN,
        "Theater Assistant (SofaBaton hubs)",
        webhook_id(entry),
        _handle_webhook,
        local_only=True,
        allowed_methods=("POST", "GET", "PUT"),
    )
    entry.async_on_unload(lambda: webhook.async_unregister(hass, webhook_id(entry)))
    engine.async_start()
    _remove_own_devices(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _place_room_entities(hass, engine)
    _update_titles(hass, entry, engine)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    integration = await async_get_integration(hass, DOMAIN)
    await async_register_panel(hass, str(integration.version))
    return True


@callback
def _move_activities(hass: HomeAssistant, entry: TheaterConfigEntry) -> None:
    """Activities kept in options (before 1.2) become their own entries, editable on the page."""
    activities = list(entry.options.get(OPT_ACTIVITIES) or [])
    if not activities:
        return
    for item in activities:
        hass.config_entries.async_add_subentry(
            entry,
            ConfigSubentry(
                data=MappingProxyType(dict(item)),
                subentry_type=SUBENTRY_ACTIVITY,
                title=item["name"],
                unique_id=f"activity_{item['id']}",
            ),
        )
    hass.config_entries.async_update_entry(
        entry, options={k: v for k, v in entry.options.items() if k != OPT_ACTIVITIES}
    )


@callback
def _remove_own_devices(hass: HomeAssistant, entry: TheaterConfigEntry) -> None:
    """Theater Assistant no longer makes devices of its own (house and room devices).

    Its room entities belong to the display's entry instead, and its house-wide
    sensor to the integration, so the integration page is just the device list.
    """
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if any(domain == DOMAIN for domain, _ in device.identifiers):
            registry.async_remove_device(device.id)


@callback
def _place_room_entities(hass: HomeAssistant, engine: Engine) -> None:
    """Room entities get their room's area (unless the user set one)."""
    registry = er.async_get(hass)
    for room in engine.house.rooms.values():
        if not room.area:
            continue
        for entity_id in (
            f"media_player.ta_{room.id}",
            f"sensor.ta_{room.id}_av_status",
            f"select.ta_{room.id}_activity",
        ):
            entry = registry.async_get(entity_id)
            if entry is not None and entry.area_id is None:
                registry.async_update_entity(entity_id, area_id=room.area)


@callback
def _update_titles(hass: HomeAssistant, entry: TheaterConfigEntry, engine: Engine) -> None:
    """Each device's entry is titled with just its name."""
    for subentry in list(entry.subentries.values()):
        device = engine.house.devices.get(subentry.data.get("id"))
        if device is not None and subentry.title != device.name:
            hass.config_entries.async_update_subentry(entry, subentry, title=device.name)


# An import adds every device and room one by one; reload once, after the last.
RELOAD_DELAY = 1.0


async def _async_reload(hass: HomeAssistant, entry: TheaterConfigEntry) -> None:
    engine = getattr(entry, "runtime_data", None)
    if engine is not None and getattr(engine, "fingerprint", None) == fingerprint(entry):
        return  # only titles changed
    pending = hass.data.setdefault(DOMAIN, {})
    if handle := pending.pop(entry.entry_id, None):
        handle()

    @callback
    def reload(_now: Any) -> None:
        pending.pop(entry.entry_id, None)
        hass.config_entries.async_schedule_reload(entry.entry_id)

    pending[entry.entry_id] = async_call_later(hass, RELOAD_DELAY, reload)


async def async_remove_entry(hass: HomeAssistant, entry: TheaterConfigEntry) -> None:
    from .repairs import async_clear

    async_clear(hass)


def webhook_id(entry: ConfigEntry) -> str:
    """Stable per install, not guessable from outside (the entry id is random), local only."""
    return f"{DOMAIN}_{entry.entry_id.lower()}"


async def _handle_webhook(hass: HomeAssistant, hook_id: str, request: web.Request) -> web.Response:
    """A command from a SofaBaton hub's virtual device. Answer at once, work afterwards."""
    try:
        remote, device, output, command, arg = bridge.parse_command(dict(request.query))
    except ValueError as err:
        _LOGGER.warning("Theater Assistant webhook: %s", err)
        return web.Response(status=400)
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        return web.Response(status=503)
    engine: Engine = entries[0].runtime_data
    hass.async_create_background_task(
        engine.async_hub_command(remote, device, output, command, arg),
        f"{DOMAIN} hub {command} {device}",
    )
    return web.Response(status=200)


async def async_unload_entry(hass: HomeAssistant, entry: TheaterConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    async_remove_panel(hass)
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
                engine.async_watch(m["room"], m["source"], mute=m["mute"], volume=m.get("volume"))
                for m in activity.members
            ),
            return_exceptions=True,
        )
        errors = [str(r) for r in results if isinstance(r, Exception)]
        engine.activity_started(
            activity.id,
            [m["room"] for m, r in zip(activity.members, results) if not isinstance(r, Exception)],
        )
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

    async def export(call: ServiceCall) -> ServiceResponse:
        entry, _ = _engine(hass)
        data = house_dict(entry)
        data.pop("rooms", None)
        if remotes := entry.options.get(OPT_REMOTES):
            data["remotes"] = [dict(r) for r in remotes]
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)
        return {"yaml": text}

    async def do_import(call: ServiceCall) -> ServiceResponse:
        entry, _ = _engine(hass)
        raw: Any = call.data.get("config")
        if raw is None:
            try:
                raw = load_yaml(call.data.get("yaml", ""))
            except ValueError as err:
                raise ServiceValidationError(str(err)) from err
        if not isinstance(raw, dict):
            raise ServiceValidationError("Not imported: the config must be a mapping")
        raw = dict(raw)
        remotes = raw.pop("remotes", None)
        if remotes is not None:
            remotes = _check_remotes(remotes)
        try:
            house = import_config(hass, entry, raw)
        except ConfigError as err:
            raise ServiceValidationError(f"Not imported: {err}") from err
        if remotes is not None:
            # The import may have reloaded the entry: the engine reads them at setup.
            entry = hass.config_entries.async_get_entry(entry.entry_id) or entry
            hass.config_entries.async_update_entry(entry, options={**entry.options, OPT_REMOTES: remotes})
            if (engine := getattr(entry, "runtime_data", None)) is not None:
                engine.remotes = {r["id"]: dict(r) for r in remotes}
        result = {
            "devices": len(house.devices),
            "rooms": len(house.rooms),
            "activities": len(house.activities),
            "warnings": house.warnings,
        }
        if remotes is not None:
            result["remotes"] = len(remotes)
        return result

    async def set_remote(call: ServiceCall) -> ServiceResponse:
        entry, engine = _engine(hass)
        device = dr.async_get(hass).async_get(call.data["hub_device"])
        if device is None or not any(
            (e := hass.config_entries.async_get_entry(eid)) is not None and e.domain == bridge.SOFABATON_DOMAIN
            for eid in device.config_entries
        ):
            raise ServiceValidationError("hub_device must be a Sofabaton X hub device")
        remote = {
            "id": call.data["id"],
            "name": call.data.get("name") or device.name_by_user or device.name or call.data["id"],
            "hub_device": device.id,
            "rooms": [_room_id(engine, r) for r in call.data["rooms"]],
        }
        if call.data.get("url"):
            remote["url"] = call.data["url"]
        if call.data.get("names"):
            remote["names"] = {str(k): str(v) for k, v in call.data["names"].items()}
        remotes = [r for r in entry.options.get(OPT_REMOTES) or [] if r.get("id") != remote["id"]]
        remotes.append(remote)
        hass.config_entries.async_update_entry(entry, options={**entry.options, OPT_REMOTES: remotes})
        engine.remotes = {r["id"]: dict(r) for r in remotes}
        devices = bridge.bridge_devices(hass, engine.house, remote["rooms"], remote.get("names"))
        return {"remote": remote, "devices": {b.key: b.name for b in devices}}

    async def remove_remote(call: ServiceCall) -> None:
        entry, engine = _engine(hass)
        remotes = [r for r in entry.options.get(OPT_REMOTES) or [] if r.get("id") != call.data["id"]]
        hass.config_entries.async_update_entry(entry, options={**entry.options, OPT_REMOTES: remotes})
        engine.remotes = {r["id"]: dict(r) for r in remotes}

    async def create_hub_devices(call: ServiceCall) -> ServiceResponse:
        entry, engine = _engine(hass)
        remote = engine.remotes.get(call.data["remote"])
        if remote is None:
            raise ServiceValidationError(f"Unknown remote {call.data['remote']!r}: add it with set_remote")
        base = remote.get("url")
        if not base:
            try:
                base = get_url(hass, allow_external=False, allow_cloud=False, prefer_external=False)
            except NoURLAvailableError as err:
                raise ServiceValidationError(
                    "Home Assistant has no local URL: set one, or pass url to set_remote"
                ) from err
        report = await bridge.async_create_on_hub(hass, engine.house, remote, webhook_id(entry), base)
        return {"remote": remote["id"], "url": base, "devices": report}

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
    hass.services.async_register(DOMAIN, "export_config", export, supports_response=SupportsResponse.ONLY)
    hass.services.async_register(
        DOMAIN,
        "set_remote",
        set_remote,
        schema=vol.Schema(
            {
                vol.Required("id"): cv.slug,
                vol.Optional("name"): cv.string,
                vol.Required("hub_device"): cv.string,
                vol.Required("rooms"): vol.All(cv.ensure_list, [cv.string]),
                vol.Optional("url"): cv.url,
                vol.Optional("names"): {cv.string: cv.string},
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "remove_remote", remove_remote, schema=vol.Schema({vol.Required("id"): cv.string})
    )
    hass.services.async_register(
        DOMAIN,
        "create_hub_devices",
        create_hub_devices,
        schema=vol.Schema({vol.Required("remote"): cv.string}),
        supports_response=SupportsResponse.OPTIONAL,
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


def _check_remotes(remotes: Any) -> list[dict[str, Any]]:
    """Remotes from an import: each needs an id, a hub device and its rooms."""
    if not isinstance(remotes, list):
        raise ServiceValidationError("Not imported: remotes must be a list")
    checked = []
    for remote in remotes:
        if not isinstance(remote, dict) or not all(remote.get(k) for k in ("id", "hub_device", "rooms")):
            raise ServiceValidationError("Not imported: each remote needs id, hub_device and rooms")
        checked.append(dict(remote))
    return checked
