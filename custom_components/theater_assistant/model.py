"""Configuration: devices with ports, the cables between them, rooms and activities.

A cable is written on the receiving end, the way people think about wiring:
``inputs: {hdmi_3: {from: lr_receiver}}`` means "HDMI 3 comes from the LR receiver".
``from`` is ``device`` (its only output) or ``device.output``.
"""

from __future__ import annotations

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
    {vol.Optional("select"): cv.string, vol.Optional("park"): cv.string}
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
        vol.Required("active"): cv.string,
        vol.Optional("on_take", default=list): _ACTIONS,
        vol.Optional("input_unreliable_while_active", default=False): bool,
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
            }
        ),
        vol.Optional("outputs", default=["out"]): vol.Any(
            vol.All(cv.ensure_list, [cv.string]), {cv.string: OUTPUT_SCHEMA}
        ),
        vol.Optional("extras", default=dict): {cv.string: EXTRA_SCHEMA},
        vol.Optional("volume"): cv.string,
        vol.Optional("transport"): cv.string,
        vol.Optional("external_users", default=list): [EXTERNAL_USER_SCHEMA],
    }
)

ROOM_SCHEMA = vol.Schema(
    {
        vol.Required("id"): _SLUG,
        vol.Required("name"): cv.string,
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
        vol.Required("members"): [
            vol.Schema(
                {
                    vol.Required("room"): _SLUG,
                    vol.Required("source"): _SLUG,
                    vol.Optional("mute", default=False): bool,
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


@dataclass
class Activity:
    id: str
    name: str
    members: list[dict[str, Any]]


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


def parse_config(raw: dict[str, Any]) -> HouseConfig:
    """Validate and build the house. ConfigError on anything unusable."""
    try:
        data = CONFIG_SCHEMA(raw or {})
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
            external_users=list(item["external_users"]),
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

    rooms: dict[str, Room] = {}
    for item in data["rooms"]:
        for key in ("display", "audio"):
            if item.get(key) and item[key] not in devices:
                raise ConfigError(f"Room {item['id']}: unknown {key} {item[key]!r}")
        rooms[item["id"]] = Room(
            id=item["id"],
            name=item["name"],
            display=item["display"],
            audio=item.get("audio") or item["display"],
            sources=list(item.get("sources") or []),
            default_source=item.get("default_source"),
        )

    activities = {
        item["id"]: Activity(item["id"], item["name"], list(item["members"]))
        for item in data["activities"]
    }
    house = HouseConfig(devices, rooms, activities)

    # Late import: graph needs the parsed house.
    from .graph import reachable_sources

    for room in rooms.values():
        reachable = reachable_sources(house, room.id)
        if not room.sources:
            room.sources = reachable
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
