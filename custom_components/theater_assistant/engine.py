"""The engine: watch, room off, release, and the state worked out from devices.

Nothing about who uses what is stored. Each room is traced from what the
devices report: the display's input, then each switch point's input, back to
a source. A device is in use while a room whose display is on (and whose Off
is not running) traces through it.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import timedelta
import logging
import re
import time
from typing import Any

from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.template import Template
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    EVENT_ROOM_CHANGED,
    OFF_STATES,
    POLL_INTERVAL,
    RELEASE_ORDER,
    ROLE_SOURCE,
    ROLE_SWITCH,
    ROOM_DEGRADED,
    ROOM_OFF,
    ROOM_ON,
    ROOM_STARTING,
    ROOM_STOPPING,
    RUN_HISTORY,
    SOURCE_OTHER,
)
from .graph import Hop, Plan, make_plan
from . import hub as bridge
from .model import Device, HouseConfig, Link

_LOGGER = logging.getLogger(__name__)

# SofaBaton bridge: Power Offs from a hub are released together this long after
# the last one; commands this close together share one run in the room's log.
HUB_OFF_SETTLE_SEC = 2.0
# A hub Power Off for a device a room still uses (the hub sends it before the
# step that moves the room off it) is retried this long, after each later command.
HUB_DEFER_OFF_SEC = 30.0
HUB_RUN_SEC = 20.0
HUB_VOLUME_QUEUE = 3


def _waits_on(
    waits: dict[str, list[asyncio.Event]],
    routed_evt: dict[str, asyncio.Event],
    device: str,
    other: str,
) -> bool:
    """Whether ``device`` already waits, directly or through others, on ``other``.

    Adding the reverse wait would then deadlock the bring-up.
    """
    owner = {id(evt): dev for dev, evt in routed_evt.items()}
    seen: set[str] = set()
    queue = [device]
    while queue:
        current = queue.pop()
        if current == other:
            return True
        if current in seen:
            continue
        seen.add(current)
        queue.extend(owner[id(evt)] for evt in waits.get(current, []) if id(evt) in owner)
    return False

MUTE_RETRY_SEC = 3
# Music must keep playing this long before it takes the room (ignores blips).
MUSIC_DEBOUNCE_SEC = 3
# A display seen off this long (turned off some other way) parks the room's hub.
HUB_OFF_SEC = 15
# A room turned off outside Theater Assistant (TV remote, Control4): once its display
# has stayed off this long, what its path used is released like a room off.
OUTSIDE_OFF_SEC = 30
OUTSIDE_OFF_IGNORE_SEC = 60  # after Theater Assistant itself turned the room off
# Shared equipment (a matrix, a source) on while nothing uses it, e.g. woken over
# HDMI by a Blu-ray going to standby, is turned off after this long.
UNUSED_OFF_SEC = 300
# A receiver's own API can report another input for a few seconds after it wakes
# (it came on over HDMI from the source): re-read before selecting, which would
# open the Sony Watch/Listen menu.
READBACK_SETTLE_WINDOW = 30  # the device came on less than this long ago
READBACK_SETTLE_TRIES = 4
READBACK_SETTLE_SEC = 1.5
UNUSED_CHECK_SEC = 60
HUB_OFF = "Powered Off"
_HUB_IDLE = (HUB_OFF, "unavailable", "unknown")
# A receiver that comes on by itself gets its sound mode again after this long.
RECEIVER_ON_DELAY = 5
# How long a sent sound mode has to show up before it is sent once more.
EXTRA_VERIFY_SEC = 4
# After a watch, a device of its path that something else turns off this soon is
# turned back on (e.g. a music integration powering its receiver off late).
GUARD_SEC = 60
_ENTITY_RE = re.compile(
    r"\b(?:media_player|binary_sensor|sensor|switch|select|input_select|input_boolean|remote|light)"
    r"\.[a-z0-9_]+"
)


@dataclass
class Trace:
    """What a room is doing, from the devices."""

    on: bool
    source: str | None = None  # a source device id, SOURCE_OTHER, or None when off
    devices: list[str] = field(default_factory=list)
    outputs: dict[str, str] = field(default_factory=dict)  # matrix device.output -> input
    # A device on the way reported no input at all (a TV starting, or on its home
    # screen): the last known path is kept instead, and nothing is released for it.
    uncertain: bool = False


@dataclass
class Run:
    room: str
    kind: str
    source: str | None
    started: float = field(default_factory=time.monotonic)
    wall: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))
    steps: list[dict[str, Any]] = field(default_factory=list)
    degraded: list[str] = field(default_factory=list)
    finished: bool = False
    duration: float | None = None

    def step(self, device: str, what: str, result: str, detail: str = "") -> None:
        self.steps.append(
            {
                "t": round(time.monotonic() - self.started, 1),
                "device": device,
                "step": what,
                "result": result,
                **({"detail": detail} if detail else {}),
            }
        )
        if result in ("failed", "timeout", "degraded"):
            self.degraded.append(f"{device}: {what} {result}")
        _LOGGER.debug("[%s %s] %s %s: %s %s", self.room, self.kind, device, what, result, detail)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "source": self.source,
            "started": self.wall,
            "duration": self.duration,
            "degraded": self.degraded,
            "steps": self.steps,
        }


def poll_interval() -> float:
    return POLL_INTERVAL


def _is_true(value: Any) -> bool:
    return str(value).strip().lower() in ("true", "on", "1", "yes")


class Engine:
    """One per config entry."""

    def __init__(self, hass: HomeAssistant, house: HouseConfig) -> None:
        self.hass = hass
        self.house = house
        self._locks: dict[str, asyncio.Lock] = {d: asyncio.Lock() for d in house.devices}
        self._room_tasks: dict[str, asyncio.Task] = {}
        self._background: set[asyncio.Task] = set()
        self.stopping: set[str] = set()
        self.starting: set[str] = set()
        self.history: dict[str, deque[Run]] = {r: deque(maxlen=RUN_HISTORY) for r in house.rooms}
        self.degraded_devices: dict[str, str] = {}
        self._traces: dict[str, Trace] = {}
        self._last_known: dict[str, Trace] = {}
        self._listeners: list[Callable[[], None]] = []
        self._music_timers: dict[str, CALLBACK_TYPE] = {}
        # (room, external user) -> whether it plays now (rooms where music takes the TV off).
        self._playing: dict[tuple[str, str], bool] = {}
        # Activities started together: id -> the rooms still on it.
        self.activities_on: dict[str, set[str]] = {}
        # Room -> the devices its last watch brought up (the path can change under
        # it, e.g. a turntable moving the receiver's input; off still covers them).
        self._last_plan: dict[str, list[str]] = {}
        # Room -> (until, plan, devices that were on) after a watch.
        self._guards: dict[str, tuple[float, Plan, set[str]]] = {}
        self._hub_timers: dict[str, CALLBACK_TYPE] = {}
        # room -> (timer, devices its path used) after its display went off outside TA
        self._outside_off: dict[str, tuple[CALLBACK_TYPE, list[str]]] = {}
        # room -> when Theater Assistant last turned it off (its TV may report off later)
        self._ta_off_at: dict[str, float] = {}
        self._unused_since: dict[str, float] = {}  # device -> on and unused since
        self._possible: dict[tuple[int, str], set[str]] = {}  # (house, room) -> devices
        self._outlet_idle_since: dict[str, float] = {}  # device -> outlet on, device off and unused since
        self._unused_unsub: CALLBACK_TYPE | None = None
        self.house_runs: deque[Run] = deque(maxlen=RUN_HISTORY)  # not tied to a room
        self._receiver_timers: dict[str, CALLBACK_TYPE] = {}
        # Set by setup: the config this engine was built from, each room's display
        # subentry (its entities go there).
        self.fingerprint: str | None = None
        self.room_subentry: dict[str, str | None] = {}
        self._unsub: CALLBACK_TYPE | None = None
        # SofaBaton bridge (hub.py): remote id -> {id, name, hub_device, rooms}.
        self.remotes: dict[str, dict[str, Any]] = {}
        self._hub_off: dict[str, list[str]] = {}  # remote -> devices whose Power Off came in
        self._hub_off_timers: dict[str, CALLBACK_TYPE] = {}
        # remote -> {device: deadline}: hub Power Offs kept because a room still used it
        self._hub_deferred: dict[str, dict[str, float]] = {}
        self._hub_runs: dict[str, Run] = {}
        self._vol_locks: dict[str, asyncio.Lock] = {}
        self._vol_waiting: dict[str, int] = {}
        self._hub_locks: dict[str, asyncio.Lock] = {}  # remote -> power/input in order
        self._powered_at: dict[str, float] = {}  # device -> when we last sent power on
        self._last_readback: dict[str, str] = {}  # device -> last value its read-back gave

    # Lifecycle and listeners

    @callback
    def async_start(self) -> None:
        entities = sorted(self._watched_entities())
        if entities:
            self._unsub = async_track_state_change_event(self.hass, entities, self._on_state)
        if mem := self.hass.data.get(DOMAIN, {}).get("memory"):
            for entity_id in entities:
                mem.remember_state(self.hass.states.get(entity_id))
        self._playing = self._music_playing()
        self._refresh(fire=False)
        self._unused_unsub = async_track_time_interval(
            self.hass,
            self._unused_tick,
            timedelta(seconds=UNUSED_CHECK_SEC),
            name="theater_assistant unused equipment",
            cancel_on_shutdown=True,
        )

    async def async_stop(self) -> None:
        for timers in (self._music_timers, self._hub_timers, self._receiver_timers, self._hub_off_timers):
            for cancel in timers.values():
                cancel()
            timers.clear()
        for cancel, _devices in self._outside_off.values():
            cancel()
        self._outside_off.clear()
        if self._unsub:
            self._unsub()
            self._unsub = None
        if self._unused_unsub:
            self._unused_unsub()
            self._unused_unsub = None
        tasks = [*self._room_tasks.values(), *self._background]
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    def _watched_entities(self) -> set[str]:
        entities: set[str] = set()
        for device in self.house.devices.values():
            entities.update(device.entities.values())
            for output in device.outputs.values():
                if output.get("select"):
                    entities.add(output["select"])
            if device.power.get("busy"):
                entities.add(device.power["busy"]["entity"])
            if device.volume:
                entities.add(device.volume)
            # Entities named in templates: power state/ready/degraded, external users.
            texts = [device.power.get(k) or "" for k in ("state", "ready", "degraded")]
            texts += [user[k] for user in device.external_users for k in ("active", "playing")]
            entities.update(u["player"] for u in device.external_users if u.get("player"))
            for text in texts:
                entities.update(_ENTITY_RE.findall(text))
        return {e for e in entities if "." in e}

    @callback
    def add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            self._listeners.remove(listener)

        return remove

    @callback
    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    @callback
    def _on_state(self, event: Event) -> None:
        new, old = event.data.get("new_state"), event.data.get("old_state")
        playing = self._music_playing()
        for key, now in playing.items():
            if now and not self._playing.get(key, True):
                self._music_started(*key)
        self._playing = playing
        if (
            new is not None
            and new.state not in OFF_STATES
            and old is not None
            and old.state in OFF_STATES
        ):
            self._receiver_came_on(new.entity_id)
        if mem := self.hass.data.get(DOMAIN, {}).get("memory"):
            mem.remember_state(event.data.get("new_state"))
        self._refresh(fire=True)
        if self._guards:
            self._guard_check()

    @callback
    def _refresh(self, *, fire: bool) -> None:
        for room_id in self.house.rooms:
            old = self._traces.get(room_id)
            new = self.trace(room_id)
            self._traces[room_id] = new
            self._activity_check(room_id, new)
            if fire and old is not None and old.on and not new.on:
                self._display_went_off(room_id)
                self._watch_outside_off(room_id, old)
            elif new.on and room_id in self._hub_timers:
                self._hub_timers.pop(room_id)()
            if new.on and room_id in self._outside_off:
                self._outside_off.pop(room_id)[0]()
            if new.on and old is not None and not old.on:
                # On again: a later off is a new one, not the late report of ours.
                self._ta_off_at.pop(room_id, None)
            if fire and old is not None and (old.on, old.source) != (new.on, new.source):
                self.hass.bus.async_fire(
                    EVENT_ROOM_CHANGED,
                    {
                        "room": room_id,
                        "from": old.source if old.on else ROOM_OFF,
                        "to": new.source if new.on else ROOM_OFF,
                        "source": new.source,
                    },
                )
        self._notify()

    # Reading devices

    def _vars(self, device: Device, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        return {**device.entities, "device_id": device.id, **(extra or {})}

    def _render(self, text: str, variables: dict[str, Any]) -> Any:
        return Template(text, self.hass).async_render(variables, parse_result=False)

    def _render_data(self, value: Any, variables: dict[str, Any]) -> Any:
        if isinstance(value, str) and "{" in value:
            return self._render(value, variables)
        if isinstance(value, dict):
            return {k: self._render_data(v, variables) for k, v in value.items()}
        if isinstance(value, list):
            return [self._render_data(v, variables) for v in value]
        return value

    def device_on(self, device: Device) -> bool:
        if device.power.get("never_power") or device.power.get("always_on"):
            return True
        if device.power.get("state"):
            return _is_true(self._render(device.power["state"], self._vars(device)))
        if not device.main:
            return True
        state = self.hass.states.get(device.main)
        return state is not None and state.state not in OFF_STATES

    def device_on_reported(self, device: Device) -> bool | None:
        """On/off as the device reports it; None when its power is only assumed.

        A `state` template is used even for a device that is never powered (a PC
        HA must not wake or sleep, but can watch)."""
        if device.power.get("state"):
            return _is_true(self._render(device.power["state"], self._vars(device)))
        if (
            device.never_power
            or device.power.get("always_on")
            or not device.power.get("trusted", True)
            or (not device.main and not device.power.get("state"))
        ):
            return None
        return self.device_on(device)

    def device_ready(self, device: Device) -> bool:
        if not self.device_on(device):
            return False
        if device.power.get("ready"):
            return _is_true(self._render(device.power["ready"], self._vars(device)))
        return True

    def device_degraded(self, device: Device) -> bool:
        text = device.power.get("degraded")
        return bool(text) and _is_true(self._render(text, self._vars(device)))

    def device_busy(self, device: Device) -> bool:
        busy = device.power.get("busy")
        if not busy:
            return False
        state = self.hass.states.get(busy["entity"])
        return state is not None and state.state in busy["states"]

    def _source_matches(self, spec: dict[str, Any], current: str | None) -> bool:
        wanted = spec.get("source")
        if not wanted or not current:
            return False
        if current in spec.get("aliases", ()):
            return True
        if spec.get("match") == "contains":
            return wanted.casefold() in current.casefold()
        return wanted == current

    def read_input(self, device: Device, output: str | None) -> tuple[str | None, bool]:
        """The input port a switch point uses now, and whether it reported one at all."""
        if device.per_output_select:
            select = device.outputs.get(output or "", {}).get("select")
            state = self.hass.states.get(select) if select else None
            if state is None or state.state in OFF_STATES:
                return None, False
            for port, spec in device.inputs.items():
                if spec.get("option") == state.state:
                    return port, True
            return None, True
        if not device.main:
            return None, False
        state = self.hass.states.get(device.main)
        current = state.attributes.get("source") if state else None
        if current in (None, ""):
            return None, False
        for port, spec in device.inputs.items():
            if self._source_matches(spec, current):
                return port, True
        return None, True

    def current_input(self, device: Device, output: str | None) -> str | None:
        return self.read_input(device, output)[0]

    def external_users_active(self, device: Device) -> list[str]:
        return [
            user["id"]
            for user in device.external_users
            if _is_true(self._render(user["active"], self._vars(device)))
        ]

    def trace(self, room_id: str) -> Trace:
        room = self.house.rooms[room_id]
        display = self.house.devices[room.display]
        if not self.device_on(display):
            self._last_known.pop(room_id, None)
            return Trace(on=False)
        trace = Trace(on=True, devices=[display.id])
        device, output = display, None
        for _ in range(len(self.house.devices) + 1):
            port, known = self.read_input(device, output)
            if not known:
                last = self._last_known.get(room_id)
                if last is not None:
                    return replace(last, uncertain=True)
                unknown = Trace(on=True, devices=[display.id], uncertain=True)
                if room.audio not in unknown.devices:
                    unknown.devices.append(room.audio)
                return unknown
            link = device.feeds.get(port or "")
            if link is None:
                trace.source = SOURCE_OTHER
                break
            if device.per_output_select:
                trace.outputs[f"{device.id}.{output}"] = port
            device, output = self.house.devices[link.device], link.port
            trace.devices.append(device.id)
            if device.role == ROLE_SOURCE or not device.is_switch_point:
                trace.source = device.id
                break
        else:
            trace.source = SOURCE_OTHER
        if room.audio not in trace.devices:
            trace.devices.append(room.audio)
        self._last_known[room_id] = trace
        return trace

    def traced(self, room_id: str) -> Trace:
        return self._traces.get(room_id) or self.trace(room_id)

    def possible_devices(self, room_id: str) -> set[str]:
        """Every device on a cable path from one of the room's sources to it."""
        key = (id(self.house), room_id)
        found = self._possible.get(key)
        if found is None:
            found = set()
            for source in self.house.rooms[room_id].sources:
                found.update(make_plan(self.house, room_id, source).devices)
            self._possible[key] = found
        return found

    def rooms_using(self, device_id: str, exclude: str | None = None) -> list[str]:
        """Rooms whose picture may come through the device. A room on with a path
        that can't be read (a switch that doesn't answer, a TV on its home screen)
        may be using anything it can reach, so nothing it could use is released."""
        users = []
        for room_id in self.house.rooms:
            if room_id == exclude or room_id in self.stopping:
                continue
            trace = self.trace(room_id)
            if not trace.on:
                continue
            if device_id in trace.devices or (
                trace.uncertain and device_id in self.possible_devices(room_id)
            ):
                users.append(room_id)
        return users

    def room_state(self, room_id: str) -> str:
        if room_id in self.stopping:
            return ROOM_STOPPING
        if room_id in self.starting:
            return ROOM_STARTING
        if not self.traced(room_id).on:
            return ROOM_OFF
        last = self.history[room_id][-1] if self.history[room_id] else None
        trace = self.traced(room_id)
        if last and last.kind == "watch" and last.degraded and last.source == trace.source:
            return ROOM_DEGRADED
        source = self.house.devices.get(trace.source or "")
        if source is not None and self.device_on_reported(source) is False:
            return ROOM_DEGRADED  # watching a source that is off
        return ROOM_ON

    # Actions

    async def _call(
        self,
        device: Device,
        spec: dict[str, Any],
        variables: dict[str, Any] | None = None,
        *,
        response: bool = False,
    ) -> Any:
        variables = self._vars(device, variables)
        if spec.get("condition") and not _is_true(self._render(spec["condition"], variables)):
            return None
        domain, _, service = spec["action"].partition(".")
        target = spec.get("target")
        if isinstance(target, dict):
            target = self._render_data(target, variables)
        elif target is not None or domain not in ("rest_command", "script", "notify"):
            entity = device.entity(target)
            target = {"entity_id": entity} if entity else None
        data = self._render_data(dict(spec.get("data") or {}), variables)
        return await self.hass.services.async_call(
            domain,
            service,
            data,
            target=target,
            blocking=True,
            return_response=response,
        )

    async def _wait(self, check: Callable[[], bool], timeout: float) -> bool:
        end = time.monotonic() + timeout
        while True:
            try:
                if check():
                    return True
            except Exception as err:  # noqa: BLE001 - a template that can't render yet
                _LOGGER.debug("Wait check failed: %r", err)
            if time.monotonic() >= end:
                return False
            await asyncio.sleep(poll_interval())

    async def _step(
        self, run: Run, device: str, what: str, work: Awaitable[Any]
    ) -> bool:
        try:
            await work
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - logged, the run carries on
            run.step(device, what, "failed", str(err))
            return False
        return True

    # Power

    @staticmethod
    def _describe(spec: dict[str, Any]) -> str:
        data = spec.get("data") or {}
        return f"{spec['action']} {data}" if data else spec["action"]

    def _default_power(self, device: Device, on: bool) -> list[dict[str, Any]]:
        main = device.main
        if not main:
            return []
        domain = main.split(".")[0]
        return [{"action": f"{domain}.turn_{'on' if on else 'off'}", "target": "main"}]

    async def _power_on(self, device: Device, run: Run, *, wait: bool = True) -> None:
        """Turn on if off. With wait=False (a hub's Power On) the command is sent and
        this returns; the device's next step (its input) waits for it to be ready."""
        if device.never_power:
            run.step(device.id, "power on", "manual" if not device.power.get("never_power") else "skipped")
            return
        async with self._locks[device.id]:
            if self.device_busy(device):
                run.step(device.id, "power on", "waiting", "busy")
                await self._wait(
                    lambda: not self.device_busy(device), device.power["busy"]["timeout"]
                )
            was_on = self.device_on(device)
            sent_at = self._powered_at.get(device.id)
            if was_on:
                run.step(device.id, "power on", "already")
            elif sent_at is not None and time.monotonic() - sent_at < device.power["warmup"]:
                # Told to turn on moments ago and still starting (a TV reports "on"
                # a few seconds late): don't send it twice, wait for it below.
                run.step(device.id, "power on", "pending", f"sent {time.monotonic() - sent_at:.1f} s ago")
            elif wait:
                await self._send_power_on(device, run)
            else:
                # A hub's Power On: send in the background (a Fire TV's turn_on over
                # ADB takes seconds) and let the hub's next command run.
                self._powered_at[device.id] = time.monotonic()
                task = self.hass.async_create_task(self._send_power_on(device, run))
                self._background.add(task)
                task.add_done_callback(self._background.discard)
            if not wait:
                return
            if not await self._wait(lambda: self.device_ready(device), device.power["warmup"]):
                run.step(device.id, "ready", "timeout", f"{device.power['warmup']:.0f} s")
            else:
                if device.power.get("settle") and device.id in self._powered_at:
                    # A device that needs a moment after power-on (the matrix ignores
                    # routes at first): the rest of it, however it was turned on.
                    left = device.power["settle"] - (time.monotonic() - self._powered_at[device.id])
                    if left > 0:
                        await asyncio.sleep(left)
                # It came up: a later power-on (it was turned off again) is sent anew.
                self._powered_at.pop(device.id, None)
            if self.device_degraded(device):
                run.step(device.id, "ready", "degraded")
                self.degraded_devices[device.id] = "degraded after power on"
            else:
                self.degraded_devices.pop(device.id, None)

    def outlet_on(self, device: Device) -> bool | None:
        outlet = device.power.get("outlet")
        if not outlet:
            return None
        state = self.hass.states.get(outlet)
        return state is not None and state.state == "on"

    def _entity_up(self, device: Device) -> bool:
        state = self.hass.states.get(device.main or "")
        return state is not None and state.state not in ("unavailable", "unknown")

    async def _outlet_power_on(self, device: Device, run: Run) -> None:
        """Power the device's outlet and wait for the device to answer again."""
        outlet = device.power["outlet"]
        if self.outlet_on(device):
            return
        self._outlet_idle_since.pop(device.id, None)
        if not await self._step(
            run,
            device.id,
            "outlet on",
            self.hass.services.async_call(
                "switch", "turn_on", target={"entity_id": outlet}, blocking=True
            ),
        ):
            return
        run.step(device.id, "outlet on", "sent", outlet)
        started = time.monotonic()
        # The entity may still read its stale state for a moment: give it a few
        # seconds before trusting "available".
        await asyncio.sleep(min(5.0, device.power["outlet_boot"]))
        if await self._wait(lambda: self._entity_up(device), device.power["outlet_boot"]):
            run.step(device.id, "outlet on", "ready", f"{time.monotonic() - started:.0f} s")
        else:
            run.step(device.id, "outlet on", "timeout", f"{device.power['outlet_boot']:.0f} s")

    async def _send_power_on(self, device: Device, run: Run) -> None:
        if device.power.get("outlet"):
            await self._outlet_power_on(device, run)
        self._powered_at[device.id] = time.monotonic()
        for spec in device.power.get("on") or self._default_power(device, True):
            await self._step(run, device.id, "power on", self._call(device, spec))
        run.step(device.id, "power on", "sent")
        for spec in device.power.get("on_extra", []):
            if await self._step(run, device.id, "power on extra", self._call(device, spec)):
                run.step(device.id, "power on extra", "sent", self._describe(spec))

    async def _power_off(self, device: Device, run: Run) -> None:
        async with self._locks[device.id]:
            if self.device_busy(device):
                run.step(device.id, "power off", "waiting", "busy")
                if not await self._wait(
                    lambda: not self.device_busy(device), device.power["busy"]["timeout"]
                ):
                    run.step(device.id, "power off", "timeout", "still busy")
                    self.degraded_devices[device.id] = "never left its busy state"
                    return
            if not self.device_on(device):
                return
            for spec in device.power.get("off") or self._default_power(device, False):
                if await self._step(run, device.id, "power off", self._call(device, spec)):
                    run.step(device.id, "power off", "sent")

    # Inputs

    async def _readback(self, device: Device, port: str) -> bool | None:
        """True/False when the input can be read, None when it can't."""
        spec = device.inputs[port]
        rb = device.input_readback
        if rb and spec.get("readback"):
            try:
                response = await self._call(
                    device, {"action": rb["action"], "data": rb.get("data") or {}}, response=True
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Read-back of %s failed: %s", device.id, err)
                return None
            value = str(self._render(rb["value"], self._vars(device, {"response": response}))).strip()
            self._last_readback[device.id] = value
            return value == spec["readback"]
        if device.main and spec.get("source"):
            state = self.hass.states.get(device.main)
            return self._source_matches(spec, state.attributes.get("source") if state else None)
        return None

    def _came_on_within(self, device: Device, seconds: float) -> bool:
        state = self.hass.states.get(device.main or "")
        if state is None or state.state in OFF_STATES:
            return False
        return (dt_util.utcnow() - state.last_changed).total_seconds() < seconds

    def _source_name(self, device: Device, spec: dict[str, Any]) -> str:
        wanted = spec["source"]
        if spec.get("match") != "contains":
            return wanted
        state = self.hass.states.get(device.main or "")
        for item in (state.attributes.get("source_list") if state else None) or []:
            if wanted.casefold() in str(item).casefold():
                return str(item)
        return wanted

    def _route_differs(self, device: Device, hop: Hop) -> bool:
        """Whether a watch has to change this hop's input (True when unknown)."""
        spec = device.inputs.get(hop.input or "", {})
        if device.input_policy.get("manual"):
            return False
        if device.per_output_select:
            select = device.outputs.get(hop.output or "", {}).get("select")
            state = self.hass.states.get(select) if select else None
            return state is None or state.state != spec.get("option")
        state = self.hass.states.get(device.main) if device.main else None
        return state is None or state.attributes.get("source") != self._source_name(device, spec)

    async def _set_input(self, device: Device, hop: Hop, run: Run) -> None:
        spec = device.inputs[hop.input]
        policy = device.input_policy
        if policy.get("manual"):
            name = spec.get("source") or spec.get("option") or hop.input
            run.step(device.id, f"input {hop.input}", "manual", f"set {name} by hand")
            return
        async with self._locks[device.id]:
            if device.per_output_select:
                select = device.outputs[hop.output]["select"]
                state = self.hass.states.get(select)
                if state is not None and state.state == spec["option"] and policy["only_if_different"]:
                    run.step(device.id, f"{hop.output} → {hop.input}", "already")
                    return
                await self._step(
                    run,
                    device.id,
                    f"{hop.output} → {hop.input}",
                    self.hass.services.async_call(
                        "select",
                        "select_option",
                        {"option": spec["option"]},
                        target={"entity_id": select},
                        blocking=True,
                    ),
                )
                ok = await self._wait(
                    lambda: (s := self.hass.states.get(select)) is not None
                    and s.state == spec["option"],
                    policy["timeout"],
                )
                run.step(device.id, f"{hop.output} → {hop.input}", "ok" if ok else "timeout")
                return
            if spec.get("always_select"):
                await self._step(
                    run,
                    device.id,
                    f"input {hop.input}",
                    self.hass.services.async_call(
                        "media_player",
                        "select_source",
                        {"source": self._source_name(device, spec)},
                        target={"entity_id": device.main},
                        blocking=True,
                    ),
                )
                await asyncio.sleep(policy["retry_delay"])
                run.step(device.id, f"input {hop.input}", "sent", "always selected")
                return
            for attempt in range(policy["retries"]):
                current = await self._readback(device, hop.input)
                if (
                    current is False
                    and attempt == 0
                    and policy["only_if_different"]
                    and device.input_readback
                    and self._came_on_within(device, READBACK_SETTLE_WINDOW)
                ):
                    seen = self._last_readback.get(device.id, "")
                    for _ in range(READBACK_SETTLE_TRIES):
                        await asyncio.sleep(READBACK_SETTLE_SEC)
                        current = await self._readback(device, hop.input)
                        if current:
                            break
                    run.step(
                        device.id,
                        f"input {hop.input}",
                        "settled" if current else "differs",
                        f"read {seen or 'nothing'} just after it came on"
                        + ("" if current else f", then {self._last_readback.get(device.id) or 'nothing'}"),
                    )
                if current and (attempt or policy["only_if_different"]):
                    run.step(device.id, f"input {hop.input}", "ok" if attempt else "already")
                    return
                await self._step(
                    run,
                    device.id,
                    f"input {hop.input}",
                    self.hass.services.async_call(
                        "media_player",
                        "select_source",
                        {"source": self._source_name(device, spec)},
                        target={"entity_id": device.main},
                        blocking=True,
                    ),
                )
                if current is None and not device.input_readback:
                    break
                await asyncio.sleep(policy["retry_delay"])
            final = await self._readback(device, hop.input)
            if final is None:
                run.step(device.id, f"input {hop.input}", "sent", "no read-back")
            else:
                run.step(device.id, f"input {hop.input}", "ok" if final else "failed")

    async def _extras(self, device: Device, port: str, run: Run, *, music_check: bool = False) -> None:
        for name, extra in device.extras.items():
            value = extra["by_input"].get(port)
            if value is None:
                continue
            if music_check and (users := self.external_users_active(device)):
                run.step(device.id, name, "skipped", f"used by {', '.join(users)}")
                continue
            if extra["delay_before"]:
                await asyncio.sleep(extra["delay_before"])
            attribute = extra.get("attribute", extra["field"])

            def current() -> Any:
                state = self.hass.states.get(device.main or "")
                return state.attributes.get(attribute) if state else None

            async def applied() -> bool:
                # The attribute can lag (songpal only refreshes it on an update), so
                # ask the integration to read the receiver again before trusting it.
                if await self._wait(lambda: current() == value, EXTRA_VERIFY_SEC / 2):
                    return True
                await self._update_entity(device.main)
                return await self._wait(lambda: current() == value, EXTRA_VERIFY_SEC / 2)

            if extra["only_if_different"]:
                await self._update_entity(device.main)
                if current() == value:
                    run.step(device.id, name, "already")
                    continue
            spec = {"action": extra["action"], "data": {extra["field"]: value}}
            if not await self._step(run, device.id, name, self._call(device, spec)):
                continue
            if current() is None:
                run.step(device.id, name, "sent", f"{value} (no read-back)")
                continue
            if await applied():
                run.step(device.id, name, "sent", value)
                continue
            # A mode sent while the receiver is still waking may not stick: once more.
            if not await self._step(run, device.id, name, self._call(device, spec)):
                continue
            if await applied():
                run.step(device.id, name, "sent again", value)
            else:
                run.step(device.id, name, "not applied", f"wanted {value}, receiver reports {current()}")

    async def _update_entity(self, entity_id: str | None) -> None:
        if not entity_id or not self.hass.services.has_service("homeassistant", "update_entity"):
            return
        try:
            await self.hass.services.async_call(
                "homeassistant", "update_entity", {"entity_id": entity_id}, blocking=True
            )
        except Exception as err:  # noqa: BLE001 - only a read-back helper
            _LOGGER.debug("update_entity %s failed: %r", entity_id, err)

    @callback
    def _receiver_came_on(self, entity_id: str) -> None:
        """A receiver with sound modes came on by itself: set its mode again."""
        for device in self.house.devices.values():
            if device.main != entity_id or not device.extras or device.id in self._receiver_timers:
                continue
            self._receiver_timers[device.id] = async_call_later(
                self.hass,
                RECEIVER_ON_DELAY,
                callback(lambda _now, d=device.id: self._receiver_check(d)),
            )

    @callback
    def _receiver_check(self, device_id: str) -> None:
        self._receiver_timers.pop(device_id, None)
        device = self.house.devices[device_id]
        if not self.device_on(device):
            return
        for room_id in self.house.rooms:
            if room_id in self.starting or room_id in self.stopping:
                return  # a watch or off is running; it sets what it needs
        for room_id in self.house.rooms:
            if device_id not in self.trace(room_id).devices or not self.trace(room_id).on:
                continue
            port = self.current_input(device, None)
            if port is None or not any(port in e["by_input"] for e in device.extras.values()):
                return
            task = self.hass.async_create_task(self._resend_extras(room_id, device, port))
            self._background.add(task)
            task.add_done_callback(self._background.discard)
            return

    async def _resend_extras(self, room_id: str, device: Device, port: str) -> None:
        run = Run(room_id, "sound mode", None)
        async with self._locks[device.id]:
            await self._extras(device, port, run, music_check=True)
        run.finished = True
        run.duration = round(time.monotonic() - run.started, 1)
        if any(s["result"] not in ("already",) for s in run.steps):
            self.history[room_id].append(run)
            self._notify()

    # The SofaBaton hub: set to Powered Off when its room goes off.

    def _hub_holder(self, hub: str, activity: str, leaving: str) -> str | None:
        """Another room that is on and uses this hub's current activity."""
        for other in self.house.rooms.values():
            if other.id == leaving or other.hub_activity_select != hub:
                continue
            if other.hub_activities and activity not in other.hub_activities:
                continue
            if other.id in self.starting:
                return other.name
            if other.id in self.stopping or not self.trace(other.id).on:
                continue
            return other.name
        return None

    async def _park_hub(self, room_id: str, run: Run) -> None:
        room = self.house.rooms[room_id]
        hub = room.hub_activity_select
        state = self.hass.states.get(hub) if hub else None
        if state is None or state.state in _HUB_IDLE:
            return
        activity = state.state
        if room.hub_activities and activity not in room.hub_activities:
            run.step(hub, "hub off", "skipped", f"{activity} is not {room.name}'s")
            return
        if holder := self._hub_holder(hub, activity, room_id):
            run.step(hub, "hub off", "kept", f"{activity} used by {holder}")
            return
        if await self._step(
            run,
            hub,
            "hub off",
            self.hass.services.async_call(
                "select", "select_option", {"option": HUB_OFF}, target={"entity_id": hub}, blocking=True
            ),
        ):
            run.step(hub, "hub off", "sent", f"was {activity}")

    @callback
    def _display_went_off(self, room_id: str) -> None:
        room = self.house.rooms[room_id]
        if not room.hub_activity_select or room_id in self.stopping or room_id in self._hub_timers:
            return
        self._hub_timers[room_id] = async_call_later(
            self.hass, HUB_OFF_SEC, callback(lambda _now, r=room_id: self._hub_check(r))
        )

    def unused_off_applies(self, device: Device) -> bool:
        """Shared equipment Theater Assistant powers and may turn off when unused."""
        power = device.power
        return (
            device.role in (ROLE_SWITCH, ROLE_SOURCE)
            and power.get("controller", "ha") == "ha"
            and not device.never_power
            and not power.get("always_on")
            and power.get("unused_off", True)
        )

    @callback
    def _unused_tick(self, _now: Any = None) -> None:
        """Turn off shared equipment that has been on with nothing using it."""
        if self.starting or self.stopping or any(not t.done() for t in self._room_tasks.values()):
            return  # something is changing; look again next time
        if any(lock.locked() for lock in self._hub_locks.values()) or self._hub_off:
            return
        now = time.monotonic()
        self._outlet_tick(now)
        for device in self.house.devices.values():
            if not self.unused_off_applies(device):
                continue
            unused = (
                self.device_on_reported(device) is True
                and not self.device_busy(device)
                and not self.rooms_using(device.id)
                and not self.external_users_active(device)
            )
            if not unused:
                self._unused_since.pop(device.id, None)
                continue
            since = self._unused_since.setdefault(device.id, now)
            if now - since < UNUSED_OFF_SEC:
                continue
            self._unused_since.pop(device.id, None)
            task = self.hass.async_create_task(self._unused_release(device.id))
            self._background.add(task)
            task.add_done_callback(self._background.discard)

    @callback
    def _outlet_tick(self, now: float) -> None:
        """Cut the outlet of a device that is off and unused (it was released, or
        turned off by something else) once that has lasted outlet_off_delay."""
        for device in self.house.devices.values():
            if not self.outlet_on(device):
                self._outlet_idle_since.pop(device.id, None)
                continue
            idle = (
                device.id not in self._powered_at
                and not self.device_on(device)
                and not self.device_busy(device)
                and not self.rooms_using(device.id)
                and not self.external_users_active(device)
            )
            if not idle:
                self._outlet_idle_since.pop(device.id, None)
                continue
            since = self._outlet_idle_since.setdefault(device.id, now)
            if now - since < device.power["outlet_off_delay"]:
                continue
            self._outlet_idle_since.pop(device.id, None)
            task = self.hass.async_create_task(self._outlet_off(device.id))
            self._background.add(task)
            task.add_done_callback(self._background.discard)

    async def _outlet_off(self, device_id: str) -> None:
        device = self.house.devices[device_id]
        run = Run("house", "outlet", None)
        if await self._step(
            run,
            device_id,
            "outlet off",
            self.hass.services.async_call(
                "switch", "turn_off", target={"entity_id": device.power["outlet"]}, blocking=True
            ),
        ):
            run.step(device_id, "outlet off", "sent", f"off and unused for {device.power['outlet_off_delay']:.0f} s")
        run.finished = True
        run.duration = round(time.monotonic() - run.started, 1)
        self.house_runs.append(run)
        _LOGGER.info("%s off and unused: turned its outlet off", device.name)
        self._notify()

    async def _unused_release(self, device_id: str) -> None:
        run = Run("house", "unused", None)
        run.step(device_id, "unused", "seen", f"on with nothing using it for {UNUSED_OFF_SEC // 60} min")
        await self._release([device_id], None, run)
        run.finished = True
        run.duration = round(time.monotonic() - run.started, 1)
        self.house_runs.append(run)
        _LOGGER.info("%s was on with nothing using it: %s", self.house.devices[device_id].name, run.steps)
        self._notify()

    @callback
    def _watch_outside_off(self, room_id: str, was: Trace) -> None:
        """The display went off. If Theater Assistant didn't do it (no off, hub
        Power Off or music take running), release the room's path once it stays off."""
        if room_id in self.stopping or room_id in self.starting or room_id in self._outside_off:
            return
        if time.monotonic() - self._ta_off_at.get(room_id, -1e9) < OUTSIDE_OFF_IGNORE_SEC:
            return  # Theater Assistant turned it off; the TV just reported it late
        devices = [d for d in dict.fromkeys([*was.devices, *self._last_plan.get(room_id, [])]) if d in self.house.devices]
        cancel = async_call_later(
            self.hass, OUTSIDE_OFF_SEC, callback(lambda _now, r=room_id: self._outside_off_check(r))
        )
        self._outside_off[room_id] = (cancel, devices)

    @callback
    def _outside_off_check(self, room_id: str) -> None:
        _cancel, devices = self._outside_off.pop(room_id, (None, []))
        if not devices or room_id in self.starting or room_id in self.stopping or self.trace(room_id).on:
            return
        # Only a display that reports itself off: unavailable or unknown (a network
        # blip, a restart) is no reason to turn shared equipment off.
        display = self.house.devices[self.house.rooms[room_id].display]
        state = self.hass.states.get(display.main or "")
        if state is None or state.state not in ("off", "standby"):
            return
        task = self.hass.async_create_task(self._outside_off_release(room_id, devices))
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _outside_off_release(self, room_id: str, devices: list[str]) -> None:
        run = Run(room_id, "off seen", None)
        run.step(self.house.rooms[room_id].display, "display", "off", f"turned off outside Theater Assistant, off {OUTSIDE_OFF_SEC} s")
        self._last_plan.pop(room_id, None)
        self._guards.pop(room_id, None)
        await self._release(devices, room_id, run)
        run.finished = True
        run.duration = round(time.monotonic() - run.started, 1)
        if len(run.steps) > 1:
            self.history[room_id].append(run)
            self._notify()

    @callback
    def _hub_check(self, room_id: str) -> None:
        self._hub_timers.pop(room_id, None)
        if room_id in self.starting or room_id in self.stopping or self.trace(room_id).on:
            return
        task = self.hass.async_create_task(self._hub_off_seen(room_id))
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _hub_off_seen(self, room_id: str) -> None:
        run = Run(room_id, "hub", None)
        await self._park_hub(room_id, run)
        run.finished = True
        run.duration = round(time.monotonic() - run.started, 1)
        if run.steps:
            run.steps.insert(0, {"t": 0, "device": self.house.rooms[room_id].display, "step": "display", "result": "off", "detail": f"seen off {HUB_OFF_SEC} s"})
            self.history[room_id].append(run)
            self._notify()

    # Watch

    def plan(self, room_id: str, source: str) -> Plan:
        if room_id not in self.house.rooms:
            raise HomeAssistantError(f"Unknown room {room_id!r}")
        plan = make_plan(self.house, room_id, source)
        for hop in plan.routes:
            device = self.house.devices[hop.device]
            if not device.per_output_select:
                continue
            for other in self.house.rooms:
                if other == room_id or other in self.stopping:
                    continue
                used = self.trace(other).outputs.get(f"{hop.device}.{hop.output}")
                if used and used != hop.input:
                    plan.errors.append(
                        f"{hop.device}.{hop.output} is in use by {other} on {used}"
                    )
        return plan

    async def async_watch(
        self, room_id: str, source: str, *, mute: bool = False, volume: float | None = None
    ) -> Run:
        plan = self.plan(room_id, source)
        if plan.errors:
            raise HomeAssistantError("; ".join(plan.errors))
        return await self._run_room(room_id, self._watch(plan, mute, volume))

    async def _run_room(self, room_id: str, work: Awaitable[Run]) -> Run:
        """One run per room: a new one cancels the old (mode: restart)."""
        old = self._room_tasks.get(room_id)
        if old is not None and not old.done():
            old.cancel()
            try:
                await old
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        task = asyncio.ensure_future(work)
        self._room_tasks[room_id] = task
        try:
            return await task
        finally:
            if self._room_tasks.get(room_id) is task:
                del self._room_tasks[room_id]
            self.starting.discard(room_id)
            self.stopping.discard(room_id)
            self._refresh(fire=True)

    async def _watch(self, plan: Plan, mute: bool, volume: float | None = None) -> Run:
        room = self.house.rooms[plan.room]
        run = Run(plan.room, "watch", plan.source)
        self.history[plan.room].append(run)
        self.stopping.discard(plan.room)
        self.starting.add(plan.room)
        self._notify()
        self._guards.pop(plan.room, None)
        before = self.trace(plan.room)
        devices = {d: self.house.devices[d] for d in plan.devices}
        dropped_plan = [d for d in self._last_plan.get(plan.room, []) if d not in devices]
        self._last_plan[plan.room] = list(plan.devices)

        # 1. Take the room from external users (music, turntable).
        for device in devices.values():
            await self._take_external(device, run)

        # 2-4. Power, route and extras, each device as soon as it may.
        on_evt = {d: asyncio.Event() for d in devices}
        routed_evt = {d: asyncio.Event() for d in devices}
        waits: dict[str, list[asyncio.Event]] = {d: [] for d in devices}
        for hop in plan.routes:
            spec = devices[hop.device].inputs[hop.input]
            if spec.get("cec_order") == "sink_input_first":
                upstream = devices[hop.device].feeds[hop.input].device
                waits[upstream].append(routed_evt[hop.device])
        display = room.display
        for device in devices.values():
            if device.power.get("wake") == "last" and device.id != display:
                waits[device.id].append(routed_evt[display])
        # A switch (the matrix) that has to change a route goes first: the source it
        # picks and the device behind its output wait for it. Otherwise the source
        # can wake the receiver by CEC and the re-route reaches an already-on
        # receiver as a new source, which pops the Sony's Watch/Listen menu.
        for hop in plan.routes:
            switch = devices[hop.device]
            if switch.role != ROLE_SWITCH or not self._route_differs(switch, hop):
                continue
            neighbours = [switch.feeds[hop.input].device] if hop.input in switch.feeds else []
            neighbours += [
                d.id
                for d in devices.values()
                if Link(switch.id, hop.output) in d.feeds.values()
            ]
            for other in neighbours:
                if other in devices and not _waits_on(waits, routed_evt, switch.id, other):
                    waits[other].append(routed_evt[switch.id])

        async def bring_up(device: Device) -> None:
            try:
                for event in waits[device.id]:
                    await event.wait()
                if device.power.get("wake") == "last" and device.power.get("wake_delay"):
                    await asyncio.sleep(device.power["wake_delay"])
                await self._power_on(device, run)
                on_evt[device.id].set()
                for hop in plan.routes:
                    if hop.device == device.id:
                        await self._set_input(device, hop, run)
                        await self._extras(device, hop.input, run)
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                run.step(device.id, "bring up", "failed", str(err))
            finally:
                on_evt[device.id].set()
                routed_evt[device.id].set()

        await asyncio.gather(*(bring_up(d) for d in devices.values()))

        # Something else may have turned a device off meanwhile (a music zone that
        # was just taken powering its receiver down late): turn it back on.
        for device in devices.values():
            if self._guarded(device) and not self.device_on(device):
                run.step(device.id, "power", "turned off by something else")
                await self._restore(device, plan, run)

        # 5. Release what this room no longer uses.
        dropped = [d for d in before.devices if before.on and d not in devices]
        dropped += [d for d in dropped_plan if d not in dropped]
        if dropped:
            await self._release(dropped, plan.room, run)

        if volume is not None:
            await self._set_volume(room.audio, volume, run)
        if mute:
            await self._mute(room.audio, run)
        run.finished = True
        run.duration = round(time.monotonic() - run.started, 1)
        self._guards[plan.room] = (
            time.monotonic() + GUARD_SEC,
            plan,
            {d.id for d in devices.values() if self._guarded(d) and self.device_on(d)},
        )
        _LOGGER.info(
            "Watch %s on %s: %s",
            self.house.source_name(plan.source),
            room.name,
            "degraded: " + ", ".join(run.degraded) if run.degraded else "ok",
        )
        return run

    async def _take_external(self, device: Device, run: Run) -> None:
        """Stop the device's active external users (music, turntable)."""
        for user in device.external_users:
            if not _is_true(self._render(user["active"], self._vars(device))):
                continue
            name = user.get("player") or user["id"]
            if user.get("player"):
                try:
                    service = await self._stop_player(user["player"])
                except HomeAssistantError as err:
                    run.step(device.id, f"take from {name}", "left playing", str(err))
                except Exception as err:  # noqa: BLE001
                    run.step(device.id, f"take from {name}", "failed", str(err))
                else:
                    run.step(device.id, f"take from {name}", "sent", service)
            for spec in user["on_take"]:
                await self._step(run, device.id, f"take from {name}", self._call(device, spec))
            if not user.get("player"):
                run.step(device.id, f"take from {name}", "sent")

    def _guarded(self, device: Device) -> bool:
        """A device Home Assistant powers and can see is off."""
        return (
            not device.never_power
            and not device.power.get("always_on")
            and device.power["controller"] == "ha"
            and bool(device.main or device.power.get("state"))
        )

    async def _restore(self, device: Device, plan: Plan, run: Run) -> None:
        await self._power_on(device, run)
        for hop in plan.routes:
            if hop.device == device.id:
                await self._set_input(device, hop, run)
                await self._extras(device, hop.input, run)

    @callback
    def _guard_check(self) -> None:
        now = time.monotonic()
        for room_id, (until, plan, alive) in list(self._guards.items()):
            if now > until:
                del self._guards[room_id]
                continue
            if room_id in self.starting or room_id in self.stopping or not self.trace(room_id).on:
                continue
            off = [d for d in alive if not self.device_on(self.house.devices[d])]
            if not off:
                continue
            del self._guards[room_id]
            self.hass.async_create_task(self._run_room(room_id, self._keep_on(room_id, plan, off)))

    async def _keep_on(self, room_id: str, plan: Plan, off: list[str]) -> Run:
        run = Run(room_id, "kept on", plan.source)
        self.history[room_id].append(run)
        self._notify()
        for device_id in off:
            run.step(device_id, "power", "turned off by something else")
            _LOGGER.info(
                "%s: %s was turned off right after a watch; turning it back on",
                self.house.rooms[room_id].name,
                self.house.devices[device_id].name,
            )
            await self._restore(self.house.devices[device_id], plan, run)
        run.finished = True
        run.duration = round(time.monotonic() - run.started, 1)
        return run

    async def _stop_player(self, entity_id: str) -> str:
        """Take a music player off the receiver without stopping other rooms' music.

        A member of a group is unjoined (the group plays on); a group leader with
        members is left alone; a lone player is turned off, or stopped if it can't be."""
        state = self.hass.states.get(entity_id)
        features = int(state.attributes.get("supported_features") or 0) if state else 0
        members = [m for m in (state.attributes.get("group_members") or [] if state else []) if m]
        grouped = len(members) > 1
        if grouped and members[0] == entity_id:
            raise HomeAssistantError(f"leads a group ({', '.join(members[1:])}); left playing")
        if grouped:
            if not features & MediaPlayerEntityFeature.GROUPING:
                raise HomeAssistantError("in a group and can't be unjoined; left playing")
            service = "unjoin"
        elif features & MediaPlayerEntityFeature.TURN_OFF:
            service = "turn_off"
        else:
            service = "media_stop"
        await self.hass.services.async_call(
            "media_player", service, target={"entity_id": entity_id}, blocking=True
        )
        return service

    # Music takes the room: the TV side goes off, the receiver stays with the music.

    def _music_users(self) -> list[tuple[str, Device, dict[str, Any]]]:
        """(room, its receiver, external user) for rooms where music takes the TV off."""
        return [
            (room.id, self.house.devices[room.audio], user)
            for room in self.house.rooms.values()
            if room.music_takes_tv_off and room.audio in self.house.devices
            for user in self.house.devices[room.audio].external_users
        ]

    def _user_playing(self, device: Device, user: dict[str, Any]) -> bool:
        try:
            return _is_true(self._render(user["playing"], self._vars(device)))
        except Exception as err:  # noqa: BLE001 - a template that can't render yet
            _LOGGER.debug("External user %s: %r", user["id"], err)
            return False

    def _music_playing(self) -> dict[tuple[str, str], bool]:
        return {
            (room_id, user["id"]): self._user_playing(device, user)
            for room_id, device, user in self._music_users()
        }

    @callback
    def _music_started(self, room_id: str, user_id: str) -> None:
        if room_id in self._music_timers:
            return
        self._music_timers[room_id] = async_call_later(
            self.hass,
            MUSIC_DEBOUNCE_SEC,
            callback(lambda _now, r=room_id, u=user_id: self._music_check(r, u)),
        )

    @callback
    def _music_check(self, room_id: str, user_id: str) -> None:
        self._music_timers.pop(room_id, None)
        for r, device, user in self._music_users():
            if r == room_id and user["id"] == user_id:
                break
        else:
            return
        if not self._user_playing(device, user):
            return  # stopped again
        if room_id in self.starting or room_id in self.stopping or not self.trace(room_id).on:
            return
        self.hass.async_create_task(
            self._run_room(room_id, self._taken(room_id, user.get("player") or user["id"]))
        )

    # Activities: rooms started together, which go off together when music takes one.

    @callback
    def activity_started(self, activity_id: str, rooms: list[str]) -> None:
        if len(rooms) > 1:
            self.activities_on[activity_id] = set(rooms)
        else:
            self.activities_on.pop(activity_id, None)

    @callback
    def _activity_check(self, room_id: str, trace: Trace) -> None:
        """A member that went off or watches something else leaves its activity."""
        if room_id in self.starting:
            return
        for activity_id, rooms in list(self.activities_on.items()):
            if room_id not in rooms:
                continue
            activity = self.house.activities.get(activity_id)
            member = next((m for m in (activity.members if activity else []) if m["room"] == room_id), None)
            if member is None or not trace.on or (trace.source and trace.source != member["source"]):
                rooms.discard(room_id)
                if len(rooms) < 2:
                    del self.activities_on[activity_id]

    def _take_partners(self, room_id: str, run: Run) -> None:
        """Music took a room started in an activity: its partner rooms go off too."""
        for activity_id, rooms in list(self.activities_on.items()):
            activity = self.house.activities.get(activity_id)
            if room_id not in rooms or activity is None:
                continue
            del self.activities_on[activity_id]
            if not activity.off_together:
                continue
            for other in rooms - {room_id}:
                if other in self.stopping or not self.trace(other).on:
                    continue
                self.stopping.add(other)
                run.step(self.house.rooms[other].display, "activity", "off too", activity.name)
                self.hass.async_create_task(self.async_room_off(other))

    async def _taken(self, room_id: str, player: str) -> Run:
        room = self.house.rooms[room_id]
        run = Run(room_id, "taken", player)
        self._ta_off_at[room_id] = time.monotonic()
        self.history[room_id].append(run)
        trace = self.trace(room_id)
        self.starting.discard(room_id)
        self.stopping.add(room_id)
        self._notify()
        self._take_partners(room_id, run)
        run.step(room.audio, "release", "kept", f"used by {player}")
        located = [d.id for d in self.house.devices.values() if room.area and d.area == room.area]
        self._guards.pop(room_id, None)
        planned = self._last_plan.pop(room_id, [])
        devices = [
            d for d in dict.fromkeys([room.display, *trace.devices, *planned, *located]) if d != room.audio
        ]
        await self._release(devices, room_id, run)
        await self._park_hub(room_id, run)
        run.finished = True
        run.duration = round(time.monotonic() - run.started, 1)
        _LOGGER.info("%s: TV side off, taken by %s", room.name, player)
        return run

    async def _set_volume(self, device_id: str, volume: float, run: Run) -> None:
        device = self.house.devices[device_id]
        entity = device.volume or device.main
        if await self._step(
            run,
            device_id,
            "volume",
            self.hass.services.async_call(
                "media_player", "volume_set", {"volume_level": volume}, target={"entity_id": entity}, blocking=True
            ),
        ):
            run.step(device_id, "volume", "sent", f"{round(volume * 100)}%")

    # The room remote: keys go to the remote of the source the room is watching.

    def requested_source(self, room_id: str) -> str | None:
        """The source the room's latest watch asked for, if the room hasn't been turned
        off since. Used when the path can't be read (the matrix doesn't answer), so the
        room's keys still reach the Fire TV it was asked to watch."""
        for run in reversed(self.history[room_id]):
            if run.kind in ("off", "off seen"):
                return None
            if run.kind in ("watch", "kept on") and run.source:
                return run.source
        return None

    def source_remote(self, room_id: str) -> tuple[Device | None, str | None, str]:
        """(source device, its remote entity, why there is none)."""
        trace = self.traced(room_id)
        if not trace.on:
            return None, None, "the room is off"
        source = trace.source
        if source is None and trace.uncertain:
            source = self.requested_source(room_id)
        device = self.house.devices.get(source or "")
        if device is None:
            return None, None, "the room's source is not known"
        remote = device.entities.get("remote")
        if remote:
            return device, remote, ""
        if device.power.get("never_power"):
            why = f"{device.name} is only watched by Home Assistant"
        elif device.power["controller"] in ("none", "manual", "hand"):
            why = f"{device.name} power is manual and it has no remote in Home Assistant"
        elif device.power["controller"] != "ha":
            why = f"{device.name} is controlled by {device.power['controller']}, not Home Assistant"
        else:
            why = f"{device.name} has no remote entity"
        return device, None, why

    async def _mute(self, device_id: str, run: Run) -> None:
        device = self.house.devices[device_id]
        entity = device.volume or device.main
        for _ in range(4):
            state = self.hass.states.get(entity or "")
            if state is not None and state.attributes.get("is_volume_muted") is True:
                run.step(device_id, "mute", "ok")
                return
            await self._step(
                run,
                device_id,
                "mute",
                self.hass.services.async_call(
                    "media_player",
                    "volume_mute",
                    {"is_volume_muted": True},
                    target={"entity_id": entity},
                    blocking=True,
                ),
            )
            await asyncio.sleep(MUTE_RETRY_SEC)
        run.step(device_id, "mute", "timeout")

    # Off and release

    async def async_room_off(self, room_id: str) -> Run:
        if room_id not in self.house.rooms:
            raise HomeAssistantError(f"Unknown room {room_id!r}")
        return await self._run_room(room_id, self._off(room_id))

    async def _off(self, room_id: str) -> Run:
        room = self.house.rooms[room_id]
        run = Run(room_id, "off", None)
        self._ta_off_at[room_id] = time.monotonic()
        self.history[room_id].append(run)
        trace = self.trace(room_id)
        self.starting.discard(room_id)
        self.stopping.add(room_id)
        self._notify()
        # The Control4 rule: everything located in the room, plus what its path used
        # elsewhere. _release keeps whatever another room or an external user needs.
        located = [
            d.id for d in self.house.devices.values() if room.area and d.area == room.area
        ]
        self._guards.pop(room_id, None)
        planned = self._last_plan.pop(room_id, [])
        devices = list(dict.fromkeys([room.display, *trace.devices, *planned, room.audio, *located]))
        await self._release(devices, room_id, run)
        await self._park_hub(room_id, run)
        run.finished = True
        run.duration = round(time.monotonic() - run.started, 1)
        return run

    async def _release(self, device_ids: list[str], room_id: str | None, run: Run) -> None:
        ordered = sorted(
            (self.house.devices[d] for d in device_ids),
            key=lambda d: RELEASE_ORDER.get(d.role, 9),
        )
        for device in ordered:
            users = self.rooms_using(device.id, exclude=room_id)
            if users:
                run.step(device.id, "release", "kept", f"used by {', '.join(users)}")
                continue
            external = self.external_users_active(device)
            if external:
                run.step(device.id, "release", "kept", f"used by {', '.join(external)}")
                continue
            if device.power.get("unroute_on_release"):
                await self._unroute(device, run)
            if device.never_power or device.power.get("always_on"):
                run.step(device.id, "release", "left on")
                continue
            if not self.device_on(device):
                continue
            if device.power.get("busy"):
                # A slow off (waiting out "starting") must not hold up the room.
                task = asyncio.ensure_future(self._power_off(device, run))
                self._background.add(task)
                task.add_done_callback(self._background.discard)
                run.step(device.id, "release", "off in background")
            else:
                await self._power_off(device, run)

    async def _unroute(self, source: Device, run: Run) -> None:
        """Point every matrix output still on this source somewhere else."""
        for switch in self.house.devices.values():
            if not switch.per_output_select:
                continue
            for output, spec in switch.outputs.items():
                port = self.current_input(switch, output)
                link = switch.feeds.get(port or "")
                if link is None or link.device != source.id:
                    continue
                park = spec.get("park") or self._fallback_park(switch, output, source.id)
                if park is None:
                    run.step(switch.id, f"unroute {output}", "skipped", "no park input")
                    continue
                await self._set_input(switch, Hop(switch.id, park, output), run)

    def _fallback_park(self, switch: Device, output: str, away_from: str) -> str | None:
        """The default source of the room this output feeds, if it enters here."""
        for room in self.house.rooms.values():
            if room.default_source in (None, away_from):
                continue
            plan = make_plan(self.house, room.id, room.default_source)
            for hop in plan.routes:
                if hop.device == switch.id and hop.output == output:
                    return hop.input
        return None

    async def async_release(self, device_id: str) -> Run:
        if device_id not in self.house.devices:
            raise HomeAssistantError(f"Unknown device {device_id!r}")
        run = Run("house", "release", None)
        await self._release([device_id], None, run)
        run.finished = True
        return run

    # SofaBaton bridge: a command from one of a hub's virtual devices (hub.py).
    # The hub runs the activity (which devices, which inputs, in what order); each
    # command is carried out here with the usual checks. Power Off is a release.

    def hub_rooms(self, remote: str) -> list[str]:
        rooms = (self.remotes.get(remote) or {}).get("rooms") or []
        return [r for r in rooms if r in self.house.rooms]

    def _hub_run(self, remote: str) -> Run:
        """One run per burst of commands from a hub, shown on each of its rooms."""
        run = self._hub_runs.get(remote)
        if run is not None and time.monotonic() - run.started < HUB_RUN_SEC:
            return run
        rooms = self.hub_rooms(remote)
        name = (self.remotes.get(remote) or {}).get("name") or remote
        run = Run(rooms[0] if rooms else remote, "hub", None)
        run.step("hub", "commands from", "received", name)
        self._hub_runs[remote] = run
        for room_id in rooms:
            self.history[room_id].append(run)
        return run

    async def async_hub_command(
        self, remote: str, device_id: str, output: str | None, command: str, arg: str | None
    ) -> None:
        device = self.house.devices.get(device_id)
        if device is None:
            _LOGGER.warning("Hub command for unknown device %s (%s)", device_id, command)
            return
        for room_id in self.hub_rooms(remote):
            # The hub is driving these rooms now: no "keep on" after an earlier watch.
            self._guards.pop(room_id, None)
        if command == bridge.CMD_POWER_OFF:
            self._queue_hub_off(remote, device_id)
            return
        if command in (bridge.CMD_VOLUME_UP, bridge.CMD_VOLUME_DOWN):
            await self._hub_volume(device, command == bridge.CMD_VOLUME_UP)
            return
        if command == bridge.CMD_MUTE:
            await self._hub_mute(device)
            return
        if command == bridge.CMD_KEY:
            remote_entity = device.entities.get("remote")
            if remote_entity and arg:
                await self.hass.services.async_call(
                    "remote", "send_command", {"command": arg}, target={"entity_id": remote_entity}
                )
            return
        # Power and inputs from one hub run one at a time, in the activity's order,
        # each waiting for the last to finish (a TV until it is ready), so the
        # order the user built holds: e.g. the TV on HDMI 3 before the receiver
        # comes on. asyncio.Lock wakes waiters in arrival order.
        lock = self._hub_locks.setdefault(remote, asyncio.Lock())
        async with lock:
            run = self._hub_run(remote)
            if command in (bridge.CMD_POWER_ON, bridge.CMD_INPUT):
                # Wanted again (e.g. switched back within the window): not an off any more.
                self._hub_deferred.get(remote, {}).pop(device_id, None)
            if command == bridge.CMD_POWER_ON:
                # Send and move on, so devices boot together; the device's input
                # step (next in the activity) waits for it to be ready.
                await self._take_external(device, run)
                await self._power_on(device, run, wait=False)
            elif command == bridge.CMD_VOLUME_SET:
                # In the activity's order, so after the device's input step: once it is
                # ready (a TV ignores volume while it starts).
                await self._hub_volume_set(device, arg, run)
            elif command == bridge.CMD_INPUT:
                if not arg or arg not in device.inputs:
                    run.step(device.id, f"input {arg}", "failed", "no such input")
                    return
                if device.per_output_select and output not in device.outputs:
                    run.step(device.id, f"input {arg}", "failed", f"no output {output!r}")
                    return
                await self._take_external(device, run)
                await self._power_on(device, run)
                await self._set_input(device, Hop(device.id, arg, output), run)
                await self._extras(device, arg, run)
            await self._retry_deferred_off(remote, run)
            run.duration = round(time.monotonic() - run.started, 1)
        self._notify()

    def _queue_hub_off(self, remote: str, device_id: str) -> None:
        """Power Offs from one hub are released together once they stop coming in."""
        pending = self._hub_off.setdefault(remote, [])
        if device_id not in pending:
            pending.append(device_id)
        if cancel := self._hub_off_timers.pop(remote, None):
            cancel()

        @callback
        def fire(_now: Any) -> None:
            self._hub_off_timers.pop(remote, None)
            task = self.hass.async_create_task(self._hub_off_now(remote))
            self._background.add(task)
            task.add_done_callback(self._background.discard)

        self._hub_off_timers[remote] = async_call_later(self.hass, HUB_OFF_SETTLE_SEC, fire)

    async def _hub_off_now(self, remote: str) -> None:
        devices = self._hub_off.pop(remote, [])
        if not devices:
            return
        run = self._hub_run(remote)
        # A room whose display got Power Off is going off: it doesn't keep anything on.
        going = [r for r in self.hub_rooms(remote) if self.house.rooms[r].display in devices]
        for room_id in going:
            self._guards.pop(room_id, None)
            self._last_plan.pop(room_id, None)
            self.starting.discard(room_id)
        self.stopping.update(going)
        for room_id in going:
            self._ta_off_at[room_id] = time.monotonic()
        self._notify()
        try:
            # After any start still running for this hub (Off pressed while it starts).
            async with self._hub_locks.setdefault(remote, asyncio.Lock()):
                await self._release(devices, None, run)
                deadline = time.monotonic() + HUB_DEFER_OFF_SEC
                deferred = self._hub_deferred.setdefault(remote, {})
                for device_id in devices:
                    if self.rooms_using(device_id):
                        deferred[device_id] = deadline
                await self._retry_deferred_off(remote, run)
        finally:
            self.stopping.difference_update(going)
        run.duration = round(time.monotonic() - run.started, 1)
        self._notify()

    async def _retry_deferred_off(self, remote: str, run: Run) -> None:
        """Release hub Power Offs that were kept while a room used the device, once
        no room does (the hub moved the room to another source after the Off)."""
        deferred = self._hub_deferred.get(remote)
        if not deferred:
            return
        now = time.monotonic()
        for device_id, deadline in list(deferred.items()):
            if now > deadline or device_id not in self.house.devices:
                deferred.pop(device_id, None)
                continue
            if self.rooms_using(device_id):
                continue
            deferred.pop(device_id, None)
            await self._release([device_id], None, run)

    async def _hub_volume(self, device: Device, up: bool) -> None:
        """One step per press. A held key repeats faster than a receiver steps:
        at most a few presses wait, the rest are dropped."""
        if self._vol_waiting.get(device.id, 0) >= HUB_VOLUME_QUEUE:
            return
        self._vol_waiting[device.id] = self._vol_waiting.get(device.id, 0) + 1
        lock = self._vol_locks.setdefault(device.id, asyncio.Lock())
        try:
            async with lock:
                entity = device.volume or device.main
                await self.hass.services.async_call(
                    "media_player",
                    "volume_up" if up else "volume_down",
                    {},
                    target={"entity_id": entity},
                    blocking=True,
                )
        except HomeAssistantError as err:
            _LOGGER.warning("%s: volume %s failed: %s", device.name, "up" if up else "down", err)
        finally:
            self._vol_waiting[device.id] -= 1

    async def _hub_volume_set(self, device: Device, arg: str | None, run: Run) -> None:
        try:
            level = max(0.0, min(100.0, float(arg or "0"))) / 100
        except ValueError:
            run.step(device.id, "volume", "failed", f"not a level: {arg!r}")
            return
        if not await self._wait(lambda: self.device_ready(device), device.power["warmup"]):
            run.step(device.id, "volume", "skipped", "not on")
            return
        await self._set_volume(device.id, level, run)
        # A TV left muted would stay silent when Volume Up is pressed later. Always
        # unmute: a TV that just came on may not report its mute state yet.
        entity = device.volume or device.main
        state = self.hass.states.get(entity or "")
        if state is not None and state.attributes.get("supported_features", 0) & MediaPlayerEntityFeature.VOLUME_MUTE:
            if await self._step(
                run,
                device.id,
                "unmute",
                self.hass.services.async_call(
                    "media_player", "volume_mute", {"is_volume_muted": False}, target={"entity_id": entity}, blocking=True
                ),
            ):
                run.step(device.id, "unmute", "sent")

    async def _hub_mute(self, device: Device) -> None:
        entity = device.volume or device.main
        state = self.hass.states.get(entity or "")
        muted = bool(state is not None and state.attributes.get("is_volume_muted"))
        await self.hass.services.async_call(
            "media_player",
            "volume_mute",
            {"is_volume_muted": not muted},
            target={"entity_id": entity},
            blocking=True,
        )
