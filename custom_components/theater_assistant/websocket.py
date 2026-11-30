"""Websocket commands for the sidebar panel: the house as it is, and a plan's dry run."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from homeassistant.helpers import device_registry as dr

from . import hub as bridge
from .const import DOMAIN, SOURCE_OTHER
from .engine import Engine
from .graph import make_plan
from .store import area_resolvers


def _engine(hass: HomeAssistant) -> Engine | None:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


def _port_name(spec: dict[str, Any], port: str) -> str:
    return spec.get("name") or spec.get("source") or spec.get("option") or port.replace("_", " ")


def house_state(hass: HomeAssistant, engine: Engine) -> dict[str, Any]:
    house = engine.house
    _area_of, area_name = area_resolvers(hass)

    def label_area(area_id: str | None) -> str | None:
        return (area_name(area_id) or area_id) if area_id else None

    traces = {room_id: engine.trace(room_id) for room_id in house.rooms}
    active_links: set[tuple[str, str]] = set()  # (device, input port) on a path in use
    for room_id, trace in traces.items():
        if not trace.on or room_id in engine.stopping:
            continue
        for device_id in trace.devices:
            device = house.devices[device_id]
            output = None
            for key, port in trace.outputs.items():
                dev, _, out = key.partition(".")
                if dev == device_id:
                    output = out
            port = engine.current_input(device, output)
            if port:
                active_links.add((device_id, port))

    rooms = []
    for room_id, room in house.rooms.items():
        trace = traces[room_id]
        history = engine.history[room_id]
        source = trace.source
        rooms.append(
            {
                "id": room.id,
                "name": room.name,
                "area": label_area(room.area),
                "state": engine.room_state(room_id),
                "source": source,
                "source_name": (
                    "Other" if source == SOURCE_OTHER else house.source_name(source) if source else None
                ),
                "path": [{"id": d, "name": house.devices[d].name} for d in trace.devices],
                "sources": [{"id": s, "name": house.source_name(s)} for s in room.sources],
                "default_source": room.default_source,
                "display": room.display,
                "audio": room.audio,
                "degraded_devices": {
                    d: engine.degraded_devices[d] for d in trace.devices if d in engine.degraded_devices
                },
                "last_run": history[-1].as_dict() if history else None,
                "entity_id": f"media_player.ta_{room_id}",
            }
        )

    devices = []
    edges = []
    for device in house.devices.values():
        inputs = []
        for port, spec in device.inputs.items():
            link = device.feeds.get(port)
            inputs.append(
                {
                    "port": port,
                    "name": _port_name(spec, port),
                    "from": (
                        {
                            "device": link.device,
                            "device_name": house.devices[link.device].name,
                            "port": link.port,
                        }
                        if link
                        else None
                    ),
                    "active": (device.id, port) in active_links,
                }
            )
            if link:
                upstream = house.devices[link.device]
                out_spec = upstream.outputs.get(link.port) or {}
                edges.append(
                    {
                        "from": link.device,
                        "from_port": _port_name(out_spec, link.port) if len(upstream.outputs) > 1 else None,
                        "to": device.id,
                        "to_port": _port_name(spec, port),
                        "active": (device.id, port) in active_links,
                    }
                )
        power = device.power
        devices.append(
            {
                "id": device.id,
                "name": device.name,
                "role": device.role,
                "area": label_area(device.area),
                "label": device.label,
                "on": engine.device_on_reported(device),
                "rooms": [house.rooms[r].name for r in engine.rooms_using(device.id)],
                "external": engine.external_users_active(device),
                "degraded": engine.degraded_devices.get(device.id),
                "power": {
                    "control": (
                        "never" if power.get("never_power") else power.get("controller", "ha")
                    ),
                    "monitor": (
                        "template" if power.get("state")
                        else "assumed" if not power.get("trusted", True) or not device.main
                        else "entity"
                    ),
                    "entity": device.main,
                },
                "inputs": inputs,
                "outputs": [
                    {"port": port, "name": _port_name(spec or {}, port)}
                    for port, spec in device.outputs.items()
                ],
                "entities": dict(device.entities),
            }
        )
    devreg = dr.async_get(hass)
    remotes = []
    for remote in engine.remotes.values():
        hub = devreg.async_get(remote.get("hub_device", ""))
        remotes.append(
            {
                "id": remote["id"],
                "name": remote.get("name") or remote["id"],
                "hub": (hub.name_by_user or hub.name) if hub else None,
                "rooms": [house.rooms[r].name for r in remote.get("rooms", []) if r in house.rooms],
                "devices": [
                    b.name for b in bridge.bridge_devices(hass, house, remote.get("rooms", []), remote.get("names"))
                ],
            }
        )
    return {
        "rooms": rooms,
        "devices": devices,
        "edges": edges,
        "remotes": remotes,
        "warnings": list(house.warnings),
    }


def explain_plan(hass: HomeAssistant, engine: Engine, room_id: str, source: str) -> dict[str, Any]:
    """What watching `source` in `room_id` would do, and why. Changes nothing."""
    house = engine.house
    plan = engine.plan(room_id, source)
    result = plan.as_dict(house)
    steps: list[dict[str, str]] = []
    for device_id in plan.devices:
        device = house.devices[device_id]
        if device.never_power:
            steps.append({"device": device.name, "action": "manual", "why": "Home Assistant doesn't power it"})
        elif engine.device_on(device):
            steps.append({"device": device.name, "action": "stays on", "why": "already on"})
        else:
            why = "woken last, after the TV" if device.power.get("wake") == "last" else "on the path"
            steps.append({"device": device.name, "action": "turn on", "why": why})
    for hop in plan.routes:
        device = house.devices[hop.device]
        spec = device.inputs[hop.input]
        wanted = _port_name(spec, hop.input)
        current = engine.current_input(device, hop.output)
        where = f" ({hop.output.replace('_', ' ')})" if device.per_output_select and hop.output else ""
        if current == hop.input:
            steps.append({"device": device.name, "action": f"keep {wanted}{where}", "why": "already set"})
        else:
            steps.append({"device": device.name, "action": f"switch to {wanted}{where}", "why": "the path goes through it"})
    before = engine.trace(room_id)
    if before.on:
        for device_id in before.devices:
            if device_id in plan.devices:
                continue
            device = house.devices[device_id]
            users = [house.rooms[r].name for r in engine.rooms_using(device_id, exclude=room_id)]
            external = engine.external_users_active(device)
            if users or external:
                steps.append(
                    {"device": device.name, "action": "stays on", "why": "used by " + ", ".join(users + external)}
                )
            elif device.never_power or device.power.get("always_on"):
                steps.append({"device": device.name, "action": "left alone", "why": "never powered"})
            else:
                steps.append({"device": device.name, "action": "turn off", "why": "no longer used"})
    result["steps"] = steps
    return result


@callback
def async_register(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_state)
    websocket_api.async_register_command(hass, ws_plan)
    websocket_api.async_register_command(hass, ws_check_remote)


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/state"})
@callback
def ws_state(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    engine = _engine(hass)
    if engine is None:
        connection.send_error(msg["id"], "not_loaded", "Theater Assistant is not set up")
        return
    connection.send_result(msg["id"], house_state(hass, engine))


@websocket_api.require_admin
@websocket_api.websocket_command(
    {vol.Required("type"): f"{DOMAIN}/plan", vol.Required("room"): str, vol.Required("source"): str}
)
@callback
def ws_plan(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    engine = _engine(hass)
    if engine is None:
        connection.send_error(msg["id"], "not_loaded", "Theater Assistant is not set up")
        return
    try:
        connection.send_result(msg["id"], explain_plan(hass, engine, msg["room"], msg["source"]))
    except Exception as err:  # noqa: BLE001 - shown in the panel
        connection.send_error(msg["id"], "plan_failed", str(err))


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/check_remote", vol.Required("remote"): str})
@websocket_api.async_response
async def ws_check_remote(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    engine = _engine(hass)
    if engine is None:
        connection.send_error(msg["id"], "not_loaded", "Theater Assistant is not set up")
        return
    remote = engine.remotes.get(msg["remote"])
    if remote is None:
        connection.send_error(msg["id"], "not_found", f"No remote {msg['remote']!r}")
        return
    try:
        connection.send_result(msg["id"], await bridge.async_check_remote(hass, engine.house, remote))
    except Exception as err:  # noqa: BLE001 - shown in the panel
        connection.send_error(msg["id"], "check_failed", str(err))
