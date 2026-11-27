"""Paths through the cables: from a room's display back to a source."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .const import ROLE_SOURCE

if TYPE_CHECKING:  # avoids an import cycle with model.py
    from .model import HouseConfig


@dataclass(frozen=True)
class Hop:
    """One device on a path: the input it must use, and the output that carries on."""

    device: str
    input: str | None  # None for the source itself
    output: str | None  # None for the display


@dataclass
class Plan:
    room: str
    source: str
    hops: list[Hop]  # display first, source last
    audio_hops: list[Hop] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def devices(self) -> list[str]:
        seen: list[str] = []
        for hop in [*self.hops, *self.audio_hops]:
            if hop.device not in seen:
                seen.append(hop.device)
        return seen

    @property
    def routes(self) -> list[Hop]:
        """Hops where an input has to be selected, display first."""
        seen: set[tuple[str, str | None]] = set()
        result: list[Hop] = []
        for hop in [*self.hops, *self.audio_hops]:
            if hop.input is not None and (hop.device, hop.output) not in seen:
                seen.add((hop.device, hop.output))
                result.append(hop)
        return result

    def as_dict(self, house: HouseConfig) -> dict[str, Any]:
        return {
            "room": self.room,
            "source": self.source,
            "devices": self.devices,
            "routes": [
                {
                    "device": hop.device,
                    "output": hop.output,
                    "input": hop.input,
                    "select": _select_text(house, hop),
                }
                for hop in self.routes
            ],
            "errors": list(self.errors),
        }


def _select_text(house: HouseConfig, hop: Hop) -> str | None:
    spec = house.devices[hop.device].inputs.get(hop.input or "", {})
    return spec.get("option") or spec.get("source")


def _search(
    house: HouseConfig, device_id: str, out_port: str | None, source: str, visited: frozenset[str]
) -> list[list[Hop]]:
    if device_id == source:
        return [[Hop(device_id, None, out_port)]]
    device = house.devices[device_id]
    results: list[list[Hop]] = []
    for port, link in device.feeds.items():
        if link.device in visited:
            continue
        for tail in _search(house, link.device, link.port, source, visited | {device_id}):
            results.append([Hop(device_id, port, out_port), *tail])
    return results


def find_path(house: HouseConfig, target: str, source: str) -> list[Hop] | None:
    """Fewest switch points; ties go to the first defined."""
    paths = _search(house, target, None, source, frozenset())
    if not paths:
        return None
    return min(paths, key=lambda p: sum(1 for hop in p if hop.input is not None))


def reachable_sources(house: HouseConfig, room_id: str) -> list[str]:
    room = house.rooms[room_id]
    return [
        device_id
        for device_id, device in house.devices.items()
        if device.role == ROLE_SOURCE and find_path(house, room.display, device_id)
    ]


def make_plan(house: HouseConfig, room_id: str, source: str) -> Plan:
    room = house.rooms[room_id]
    plan = Plan(room=room_id, source=source, hops=[])
    if source not in room.sources:
        plan.errors.append(f"{source} is not a source of {room.name}")
        return plan
    hops = find_path(house, room.display, source)
    if hops is None:
        plan.errors.append(f"No cable path from {source} to {room.display}")
        return plan
    plan.hops = hops
    if room.audio not in plan.devices:
        audio = find_path(house, room.audio, source)
        if audio is None:
            plan.errors.append(f"No cable path from {source} to {room.audio}")
        else:
            plan.audio_hops = audio
    return plan
