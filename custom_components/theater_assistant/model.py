"""Configuration: devices with ports, the cables between them, rooms and activities.

A cable is written on the receiving end, the way people think about wiring:
``inputs: {hdmi_3: {from: lr_receiver}}`` means "HDMI 3 comes from the LR receiver".
``from`` is ``device`` (its only output) or ``device.output``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import voluptuous as vol

from homeassistant.helpers import config_validation as cv

from .const import (
    CONTROLLER_HA,
    CONTROLLER_NONE,
    CONTROLLER_SOFABATON,
    DEFAULT_BUSY_TIMEOUT,
    DEFAULT_RETRY_DELAY,
    DEFAULT_WAKE_DELAY,
    DEFAULT_WARMUP,
    ROLE_DISPLAY,
    ROLE_PROCESSOR,
    ROLE_SOURCE,
    ROLE_SWITCH,
    ROLES,
)

_SECONDS = vol.All(vol.Coerce(float), vol.Range(min=0, max=600))
_SLUG = vol.All(str, vol.Match(r"^[a-z0-9_]+$"))
_ACTION = vol.Schema(
    {
        vol.Required("action"): cv.string,
        vol.Optional("target"): vol.Any(cv.string, dict),
        vol.Optional("data", default=dict): dict,
        # Template; the action is skipped unless it renders true.
        vol.Optional("condition"): cv.string,
    }
)
_ACTIONS = vol.All(cv.ensure_list, [_ACTION])

POWER_SCHEMA = vol.Schema(
    {
        vol.Optional("controller", default=CONTROLLER_HA): vol.In(
            [CONTROLLER_HA, CONTROLLER_NONE, CONTROLLER_SOFABATON]
        ),
        vol.Optional("on"): _ACTIONS,
        vol.Optional("off"): _ACTIONS,
        vol.Optional("on_extra", default=list): _ACTIONS,
        vol.Optional("state"): cv.string,
        vol.Optional("ready"): cv.string,
        vol.Optional("degraded"): cv.string,
        vol.Optional("trusted", default=True): bool,
        vol.Optional("warmup", default=DEFAULT_WARMUP): _SECONDS,
        vol.Optional("settle", default=0): _SECONDS,
        vol.Optional("always_on", default=False): bool,
        vol.Optional("never_power", default=False): bool,
        vol.Optional("wake", default="normal"): vol.In(["normal", "last"]),
        vol.Optional("wake_delay", default=DEFAULT_WAKE_DELAY): _SECONDS,
        vol.Optional("busy"): vol.Schema(
            {
                vol.Required("entity"): cv.string,
                vol.Required("states"): vol.All(cv.ensure_list, [cv.string]),
                vol.Optional("timeout", default=DEFAULT_BUSY_TIMEOUT): _SECONDS,
            }
        ),
        vol.Optional("unroute_on_release", default=False): bool,
        # Shared equipment (a matrix, a source) that is on while no room or music uses
        # it is turned off after a while; false leaves it alone.
        vol.Optional("unused_off"): bool,
        # A switched outlet that powers the device (a smart plug or power-strip
        # channel). Turned on before the device's own power on, and off once the
        # device has been off with nothing using it for outlet_off_delay.
        vol.Optional("outlet"): cv.entity_id,
        # After the outlet comes on: wait up to this long for the device's entity
        # to be available again before sending its power on.
        vol.Optional("outlet_boot", default=60): _SECONDS,
        vol.Optional("outlet_off_delay", default=120): _SECONDS,
    }
)

INPUT_SCHEMA = vol.Schema(
    {
        vol.Optional("from"): cv.string,
        vol.Optional("source"): cv.string,  # media_player source
        vol.Optional("option"): cv.string,  # select option (matrix)
        vol.Optional("match", default="exact"): vol.In(["exact", "contains"]),
        # Other names the device may report for this input (e.g. a TV showing the
        # CEC name of the receiver on HDMI 3). Only used to read the input back.
        vol.Optional("aliases", default=list): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("readback"): cv.string,  # value input_readback returns for it
        # No known read-back value: select it every time (sent once per watch).
        vol.Optional("always_select", default=False): bool,
        vol.Optional("cec_order"): vol.In(["sink_input_first"]),
        vol.Optional("name"): cv.string,
    }
)

OUTPUT_SCHEMA = vol.Schema(
    {
        vol.Optional("select"): cv.string,
        vol.Optional("park"): cv.string,
        vol.Optional("name"): cv.string,  # friendly name
    }
)

EXTRA_SCHEMA = vol.Schema(
    {
        vol.Required("action"): cv.string,
        vol.Required("field"): cv.string,
        vol.Optional("attribute"): cv.string,
        vol.Required("by_input"): {cv.string: cv.string},
        vol.Optional("only_if_different", default=True): bool,
        vol.Optional("delay_before", default=0): _SECONDS,
    }
)

EXTERNAL_USER_SCHEMA = vol.Schema(
    {
        vol.Required("id"): cv.string,
        # A music player using this receiver (e.g. a Music Assistant player). It is
        # active while on, taken by turning it off (or stopping it), and its starting
        # to play can turn the room's TV side off (room setting).
        vol.Optional("player"): cv.entity_id,
        vol.Optional("active"): cv.string,
        # When it takes the room (TV side off); defaults to `active`.
        vol.Optional("playing"): cv.string,
        vol.Optional("on_take", default=list): _ACTIONS,
        vol.Optional("input_unreliable_while_active", default=False): bool,
    }
)

# On a display: the room it makes (all optional; rooms are worked out).
ROOM_OVERRIDE_SCHEMA = vol.Schema(
    {
        vol.Optional("id"): _SLUG,
        vol.Optional("name"): cv.string,
        vol.Optional("sources"): vol.All(cv.ensure_list, [_SLUG]),
        vol.Optional("hidden_sources", default=list): vol.All(cv.ensure_list, [_SLUG]),
        vol.Optional("default_source"): _SLUG,
        vol.Optional("audio"): _SLUG,
        vol.Optional("not_a_room", default=False): bool,
        # Turn the TV side off when a music player on the room's receiver starts.
        vol.Optional("music_takes_tv_off", default=False): bool,
        # The room's SofaBaton hub activity select, set to "Powered Off" then.
        vol.Optional("hub_activity_select"): cv.entity_id,
        # A hub shared with another room: this room uses it only in these activities
        # (empty: in all of them). It is parked only when no room still uses it.
        vol.Optional("hub_activities", default=list): vol.All(cv.ensure_list, [cv.string]),
    }
)

DEVICE_SCHEMA = vol.Schema(
    {
        vol.Required("id"): _SLUG,
        vol.Required("name"): cv.string,
        vol.Required("role"): vol.In(ROLES),
        vol.Optional("entities", default=dict): {cv.string: cv.string},
        vol.Optional("power", default=dict): POWER_SCHEMA,
        vol.Optional("inputs", default=dict): {cv.string: INPUT_SCHEMA},
        vol.Optional("input_readback"): vol.Schema(
            {
                vol.Required("action"): cv.string,
                vol.Optional("data", default=dict): dict,
                vol.Required("value"): cv.string,
            }
        ),
        vol.Optional("input_policy", default=dict): vol.Schema(
            {
                vol.Optional("only_if_different", default=True): bool,
                vol.Optional("retries", default=3): vol.All(int, vol.Range(min=1, max=10)),
                vol.Optional("retry_delay", default=DEFAULT_RETRY_DELAY): _SECONDS,
                vol.Optional("timeout", default=10): _SECONDS,
                # Input control "none": the person sets it; the plan says so.
                vol.Optional("manual", default=False): bool,
            }
        ),
        vol.Optional("outputs", default=["out"]): vol.Any(
            vol.All(cv.ensure_list, [cv.string]), {cv.string: OUTPUT_SCHEMA}
        ),
        vol.Optional("extras", default=dict): {cv.string: EXTRA_SCHEMA},
        vol.Optional("volume"): cv.string,
        vol.Optional("transport"): cv.string,
        vol.Optional("external_users", default=list): [EXTERNAL_USER_SCHEMA],
        vol.Optional("area"): cv.string,
        vol.Optional("ha_device"): cv.string,
        vol.Optional("model"): cv.string,
        vol.Optional("label", default=False): bool,
        vol.Optional("room"): ROOM_OVERRIDE_SCHEMA,
    }
)

ROOM_SCHEMA = vol.Schema(
    {
        vol.Required("id"): _SLUG,
        vol.Optional("name"): cv.string,
        vol.Required("display"): _SLUG,
        vol.Optional("audio"): _SLUG,
        vol.Optional("sources"): vol.All(cv.ensure_list, [_SLUG]),
        vol.Optional("default_source"): _SLUG,
    }
)

ACTIVITY_SCHEMA = vol.Schema(
    {
        vol.Required("id"): _SLUG,
        vol.Required("name"): cv.string,
        # When music takes one member room, the others go off too.
        vol.Optional("off_together", default=True): bool,
        vol.Required("members"): [
            vol.Schema(
                {
                    vol.Required("room"): _SLUG,
                    vol.Required("source"): _SLUG,
                    vol.Optional("mute", default=False): bool,
                    # Start volume, 0-1 (the room's audio).
                    vol.Optional("volume"): vol.All(vol.Coerce(float), vol.Range(min=0, max=1)),
                }
            )
        ],
    }
)

CONFIG_SCHEMA = vol.Schema(
    {
        vol.Optional("devices", default=list): [DEVICE_SCHEMA],
        vol.Optional("rooms", default=list): [ROOM_SCHEMA],
        vol.Optional("activities", default=list): [ACTIVITY_SCHEMA],
    }
)


class ConfigError(Exception):
    """The configuration is not usable."""


@dataclass(frozen=True)
class Link:
    """A cable end: ``device`` output ``port``."""

    device: str
    port: str


@dataclass
class Device:
    id: str
    name: str
    role: str
    entities: dict[str, str]
    power: dict[str, Any]
    inputs: dict[str, dict[str, Any]]
    input_readback: dict[str, Any] | None
    input_policy: dict[str, Any]
    outputs: dict[str, dict[str, Any]]
    extras: dict[str, dict[str, Any]]
    volume: str | None
    transport: str | None
    external_users: list[dict[str, Any]]
    area: str | None = None
    label: bool = False
    room: dict[str, Any] = field(default_factory=dict)  # overrides, displays only
    feeds: dict[str, Link] = field(default_factory=dict)  # input port -> upstream

    @property
    def main(self) -> str | None:
        return self.entities.get("main") or self.entities.get("power")

    @property
    def is_switch_point(self) -> bool:
        return bool(self.inputs)

    @property
    def per_output_select(self) -> bool:
        """A matrix: each output has its own input select."""
        return any(o.get("select") for o in self.outputs.values())

    @property
    def never_power(self) -> bool:
        return bool(self.power.get("never_power")) or self.power["controller"] == CONTROLLER_NONE

    def entity(self, ref: str | None) -> str | None:
        """A role name (main, remote, ...) or an entity id."""
        if ref is None or ref == "main":
            return self.main
        return self.entities.get(ref, ref)


@dataclass
class Room:
    id: str
    name: str
    display: str
    audio: str
    sources: list[str]
    default_source: str | None
    area: str | None = None
    music_takes_tv_off: bool = False
    hub_activity_select: str | None = None
    hub_activities: list[str] = field(default_factory=list)


@dataclass
class Activity:
    id: str
    name: str
    members: list[dict[str, Any]]
    off_together: bool = True


@dataclass
class HouseConfig:
    devices: dict[str, Device]
    rooms: dict[str, Room]
    activities: dict[str, Activity]
    warnings: list[str] = field(default_factory=list)

    def source_name(self, device_id: str) -> str:
        device = self.devices.get(device_id)
        return device.name if device else device_id


def _parse_link(text: str, devices: dict[str, Device]) -> Link:
    device_id, _, port = text.partition(".")
    device = devices.get(device_id)
    if device is None:
        raise ConfigError(f"Unknown device {device_id!r} in from: {text!r}")
    if not port:
        if len(device.outputs) != 1:
            raise ConfigError(
                f"{device_id} has outputs {sorted(device.outputs)}: name one in {text!r}"
            )
        port = next(iter(device.outputs))
    elif port not in device.outputs:
        raise ConfigError(f"{device_id} has no output {port!r}")
    return Link(device_id, port)


def _normalize_device(item: dict[str, Any]) -> dict[str, Any]:
    """1.1 keys (power control/monitor, input control) onto the 1.0 ones."""
    item = dict(item)
    power = dict(item.get("power") or {})
    control = power.pop("control", None)
    if isinstance(control, dict):
        by = control.get("by", CONTROLLER_HA)
        power.setdefault("controller", by)
        if control.get("on"):
            power.setdefault("on", control["on"])
        if control.get("off"):
            power.setdefault("off", control["off"])
    monitor = power.pop("monitor", None)
    if isinstance(monitor, dict):
        by = monitor.get("by", "ha")
        if by == "ha" and monitor.get("template"):
            power.setdefault("state", monitor["template"])
        elif by == "ha" and monitor.get("entity"):
            entity = monitor["entity"]
            power.setdefault(
                "state",
                "{{ states('%s') not in ['off', 'standby', 'unavailable', 'unknown', ''] }}" % entity,
            )
        elif by in ("assumed", "none"):
            power["trusted"] = False
    if power:
        item["power"] = power
    input_fn = item.pop("input", None)
    if isinstance(input_fn, dict):
        control = input_fn.get("control") or {}
        if control.get("by") == "none":
            item.setdefault("input_policy", {})
            item["input_policy"] = {**item["input_policy"], "manual": True}
        monitor = input_fn.get("monitor") or {}
        if monitor.get("readback"):
            item.setdefault("input_readback", monitor["readback"])
    for key in ("volume", "transport"):
        if isinstance(item.get(key), dict):
            item.pop(key)  # 1.1 function blocks: per-function control comes later
    for port in (item.get("inputs") or {}).values():
        if isinstance(port, dict) and "select" in port and "source" not in port and "option" not in port:
            port["source"] = port.pop("select")
    return item


def _check_loops(devices: dict[str, Device]) -> None:
    """Refuse wiring that goes round in a circle (A feeds B feeds A)."""
    state: dict[str, int] = {}  # 1 = being visited, 2 = done

    def visit(device_id: str, trail: list[str]) -> None:
        if state.get(device_id) == 2:
            return
        if state.get(device_id) == 1:
            loop = trail[trail.index(device_id):] + [device_id]
            names = " → ".join(devices[d].name for d in reversed(loop))
            raise ConfigError(f"The wiring goes round in a loop: {names}")
        state[device_id] = 1
        for link in devices[device_id].feeds.values():
            visit(link.device, [*trail, device_id])
        state[device_id] = 2

    for device_id in devices:
        visit(device_id, [])


_OFF_LIST = "['off', 'standby', 'unavailable', 'unknown', '']"


def _external_user(user: dict[str, Any]) -> dict[str, Any]:
    """A music player user gets its `active` template from its player."""
    user = dict(user)
    if user.get("player"):
        # `active` (holding): playing, paused, or idle but still joined to a group; it
        # is taken on Watch and keeps the receiver on at release. A lone idle player
        # doesn't hold (Music Assistant players sit idle while their receiver is off).
        # `playing`: it plays, which is what takes the room (music takes the TV off).
        p = user["player"]
        user.setdefault(
            "active",
            "{{ states('%s') in ['playing', 'buffering', 'paused'] or (is_state('%s', 'idle') "
            "and (state_attr('%s', 'group_members') or []) | length > 1) }}" % (p, p, p),
        )
        user.setdefault("playing", "{{ states('%s') in ['playing', 'buffering'] }}" % user["player"])
    if not user.get("active"):
        raise ConfigError(f"External user {user['id']!r} needs `player` or `active`")
    user.setdefault("playing", user["active"])
    return user


def _title(area_id: str) -> str:
    return area_id.replace("_", " ").title()


def _nearest_processor(devices: dict[str, Device], display: Device) -> str:
    """The receiver feeding a display, else the display itself (its own speakers)."""
    seen = {display.id}
    queue = [link.device for link in display.feeds.values()]
    while queue:
        device_id = queue.pop(0)
        if device_id in seen:
            continue
        seen.add(device_id)
        device = devices[device_id]
        if device.role == ROLE_PROCESSOR:
            return device_id
        queue.extend(link.device for link in device.feeds.values())
    return display.id


def parse_config(
    raw: dict[str, Any],
    area_of: Callable[[dict[str, Any]], str | None] | None = None,
    area_name: Callable[[str], str | None] | None = None,
) -> HouseConfig:
    """Validate and build the house. ConfigError on anything unusable.

    ``area_of`` gives a device's HA area when the config has none (from its HA
    device or main entity); ``area_name`` the area's name.
    """
    raw = dict(raw or {})
    raw["devices"] = [
        _normalize_device(d)
        for d in [*(raw.pop("equipment", None) or []), *(raw.get("devices") or [])]
    ]
    try:
        data = CONFIG_SCHEMA(raw)
    except vol.Invalid as err:
        raise ConfigError(str(err)) from err

    devices: dict[str, Device] = {}
    for item in data["devices"]:
        if item["id"] in devices:
            raise ConfigError(f"Device {item['id']!r} defined twice")
        outputs = item["outputs"]
        if isinstance(outputs, list):
            outputs = {name: {} for name in outputs}
        devices[item["id"]] = Device(
            id=item["id"],
            name=item["name"],
            role=item["role"],
            entities=dict(item["entities"]),
            power=dict(item["power"]),
            inputs=dict(item["inputs"]),
            input_readback=item.get("input_readback"),
            input_policy=dict(item["input_policy"]),
            outputs=outputs,
            extras=dict(item["extras"]),
            volume=item.get("volume"),
            transport=item.get("transport"),
            external_users=[_external_user(u) for u in item["external_users"]],
            area=item.get("area") or (area_of(item) if area_of else None),
            label=item["label"],
            room=dict(item.get("room") or {}),
        )

    feeding: dict[Link, str] = {}
    for device in devices.values():
        for port, spec in device.inputs.items():
            if "from" not in spec:
                continue
            link = _parse_link(spec["from"], devices)
            if link in feeding:
                raise ConfigError(
                    f"{link.device}.{link.port} feeds both {feeding[link]} and {device.id}.{port}"
                )
            feeding[link] = f"{device.id}.{port}"
            device.feeds[port] = link
        if device.per_output_select:
            for port, spec in device.inputs.items():
                if "option" not in spec:
                    raise ConfigError(f"{device.id}.{port} needs `option` (its select text)")

    # 1.0 rooms are folded into overrides on their display.
    for item in data["rooms"]:
        display = devices.get(item["display"])
        if display is None:
            raise ConfigError(f"Room {item['id']}: unknown display {item['display']!r}")
        if item.get("audio") and item["audio"] not in devices:
            raise ConfigError(f"Room {item['id']}: unknown audio {item['audio']!r}")
        override = {"id": item["id"]}
        for key in ("name", "audio", "sources", "default_source"):
            if item.get(key):
                override[key] = item[key]
        display.room = {**override, **display.room}

    _check_loops(devices)

    rooms: dict[str, Room] = {}
    warnings: list[str] = []
    for display in devices.values():
        if display.role != ROLE_DISPLAY or display.room.get("not_a_room"):
            continue
        room_id = display.room.get("id") or display.area
        if not room_id:
            warnings.append(f"{display.id}: a display with no area is not a room yet")
            continue
        if room_id in rooms:
            raise ConfigError(
                f"Room {room_id!r} has two displays, {rooms[room_id].display} and {display.id}: "
                "give one a different room id, or mark it not a room"
            )
        audio = display.room.get("audio") or _nearest_processor(devices, display)
        if audio not in devices:
            raise ConfigError(f"Room {room_id}: unknown audio {audio!r}")
        name = display.room.get("name") or (
            (area_name(display.area) if area_name and display.area else None)
            or _title(display.area or room_id)
        )
        rooms[room_id] = Room(
            id=room_id,
            name=name,
            display=display.id,
            audio=audio,
            sources=list(display.room.get("sources") or []),
            default_source=display.room.get("default_source"),
            area=display.area,
            music_takes_tv_off=bool(display.room.get("music_takes_tv_off")),
            hub_activity_select=display.room.get("hub_activity_select"),
            hub_activities=list(display.room.get("hub_activities") or []),
        )

    activities = {
        item["id"]: Activity(item["id"], item["name"], list(item["members"]), item["off_together"])
        for item in data["activities"]
    }
    house = HouseConfig(devices, rooms, activities, warnings=warnings)

    # Late import: graph needs the parsed house.
    from .graph import reachable_sources

    for room in rooms.values():
        reachable = reachable_sources(house, room.id)
        hidden = devices[room.display].room.get("hidden_sources") or []
        if not room.sources:
            room.sources = [s for s in reachable if s not in hidden]
        for source in room.sources:
            if source not in devices:
                raise ConfigError(f"Room {room.id}: unknown source {source!r}")
            if source not in reachable:
                raise ConfigError(f"Room {room.id}: {source} can't reach its display")
        if room.default_source and room.default_source not in room.sources:
            raise ConfigError(f"Room {room.id}: default source is not one of its sources")
        if not room.default_source and room.sources:
            room.default_source = room.sources[0]
    for activity in activities.values():
        for member in activity.members:
            room = rooms.get(member["room"])
            if room is None or member["source"] not in room.sources:
                raise ConfigError(
                    f"Activity {activity.id}: {member['room']} can't watch {member['source']}"
                )
    for device in devices.values():
        if device.is_switch_point and not device.per_output_select:
            if not device.input_readback and not device.main:
                house.warnings.append(f"{device.id}: no way to read its input back")
        if device.role == ROLE_SWITCH and not device.per_output_select and len(device.outputs) > 1:
            house.warnings.append(f"{device.id}: several outputs but no per-output select")
        if device.role == ROLE_SOURCE and device.inputs:
            house.warnings.append(f"{device.id}: a source with inputs")
    return house
