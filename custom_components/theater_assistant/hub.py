"""SofaBaton bridge: virtual devices on a hub that call Theater Assistant.

Theater Assistant puts one Wi-Fi device on a SofaBaton hub for each piece of
equipment a remote's rooms use (one per output for a matrix). The user builds
activities in the SofaBaton app with them. Every command is an HTTP call from
the hub to Theater Assistant's webhook, which the engine carries out over IP.

See docs/PLAN-remotes.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import importlib
import logging
import re
from typing import Any
from urllib.parse import urlencode

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .const import ROLE_DISPLAY, ROLE_PROCESSOR, ROLE_SOURCE, ROLE_SWITCH
from .graph import make_plan
from .model import Device, HouseConfig

_LOGGER = logging.getLogger(__name__)

SOFABATON_DOMAIN = "sofabaton_x1s"
NAME_MAX = 20
# Commands one create_wifi_device call takes; the rest are added one by one.
CREATE_MAX = 10

CMD_POWER_ON = "power_on"
CMD_POWER_OFF = "power_off"
CMD_INPUT = "input"
CMD_VOLUME_UP = "volume_up"
CMD_VOLUME_DOWN = "volume_down"
CMD_MUTE = "mute"
CMD_VOLUME_SET = "volume_set"  # arg: level in percent, e.g. "0"
CMD_KEY = "key"
COMMANDS = (
    CMD_POWER_ON, CMD_POWER_OFF, CMD_INPUT, CMD_VOLUME_UP, CMD_VOLUME_DOWN, CMD_MUTE, CMD_VOLUME_SET, CMD_KEY,
)

# Keys for a source whose remote is an Android TV / Fire TV remote entity.
ANDROIDTV_KEYS: list[tuple[str, str]] = [
    ("Up", "UP"),
    ("Down", "DOWN"),
    ("Left", "LEFT"),
    ("Right", "RIGHT"),
    ("OK", "CENTER"),
    ("Back", "BACK"),
    ("Home", "HOME"),
    ("Menu", "MENU"),
    ("Play Pause", "MEDIA_PLAY_PAUSE"),
    ("Rewind", "MEDIA_REWIND"),
    ("Fast Forward", "MEDIA_FAST_FORWARD"),
]


@dataclass
class BridgeCommand:
    name: str  # as shown on the hub
    command: str  # one of COMMANDS
    arg: str | None = None  # input port or key


@dataclass
class BridgeDevice:
    key: str  # device id, or device.output for a matrix output
    name: str
    device: str
    output: str | None
    commands: list[BridgeCommand] = field(default_factory=list)

    def index(self, command: str, arg: str | None = None) -> int | None:
        """1-based command id on the hub."""
        for i, cmd in enumerate(self.commands, start=1):
            if cmd.command == command and (arg is None or cmd.arg == arg):
                return i
        return None

    @property
    def input_ids(self) -> list[int]:
        return [i for i, c in enumerate(self.commands, start=1) if c.command == CMD_INPUT]


def hub_name(text: str) -> str:
    """A name the hub accepts: letters, numbers, spaces and simple punctuation, 20 characters."""
    text = text.replace("→", " ").replace("+", " and ")
    text = re.sub(r"[^A-Za-z0-9 \-./&]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:NAME_MAX].strip() or "Device"


def remote_devices(house: HouseConfig, rooms: list[str]) -> set[tuple[str, str | None]]:
    """(device, matrix output) for everything on any path of these rooms."""
    used: set[tuple[str, str | None]] = set()
    for room_id in rooms:
        room = house.rooms.get(room_id)
        if room is None:
            continue
        for source in room.sources:
            plan = make_plan(house, room_id, source)
            if plan.errors:
                continue
            for device_id in plan.devices:
                device = house.devices[device_id]
                if device.per_output_select:
                    for hop in plan.routes:
                        if hop.device == device_id:
                            used.add((device_id, hop.output))
                else:
                    used.add((device_id, None))
    return used


def _rooms_of_output(house: HouseConfig, device_id: str, output: str) -> list[str]:
    names = []
    for room in house.rooms.values():
        for source in room.sources:
            plan = make_plan(house, room.id, source)
            if any(h.device == device_id and h.output == output for h in plan.routes):
                names.append(room.name)
                break
    return names


def _input_name(house: HouseConfig, device: Device, port: str) -> str:
    spec = device.inputs[port]
    if device.role == ROLE_SWITCH:
        link = device.feeds.get(port)
        if link is not None:
            return house.devices[link.device].name
    return spec.get("name") or spec.get("source") or spec.get("option") or port


def bridge_devices(
    hass: HomeAssistant | None,
    house: HouseConfig,
    rooms: list[str],
    names: dict[str, str] | None = None,
) -> list[BridgeDevice]:
    """The virtual devices a remote serving these rooms needs, in a stable order.

    ``names`` (device id, or device.output for a matrix output) overrides the name
    on the hub, e.g. when the hub already has a Bluetooth device of that name."""
    names = names or {}
    result: list[BridgeDevice] = []
    audio_devices = {house.rooms[r].audio for r in rooms if r in house.rooms}
    order = {ROLE_SWITCH: 0, ROLE_DISPLAY: 1, ROLE_PROCESSOR: 2, ROLE_SOURCE: 3}
    used = sorted(
        remote_devices(house, rooms),
        key=lambda d: (order.get(house.devices[d[0]].role, 9), d[0], d[1] or ""),
    )
    for device_id, output in used:
        device = house.devices[device_id]
        powered = not device.never_power
        if device.role == ROLE_SWITCH and output:
            where = _rooms_of_output(house, device_id, output)
            name = f"Matrix {where[0]}" if where else f"{device.name} {output}"
            bridge = BridgeDevice(f"{device_id}.{output}", hub_name(name), device_id, output)
        else:
            bridge = BridgeDevice(device_id, hub_name(device.name), device_id, None)
        if bridge.key in names:
            bridge.name = hub_name(names[bridge.key])
        if powered:
            bridge.commands.append(BridgeCommand("Power On", CMD_POWER_ON))
            bridge.commands.append(BridgeCommand("Power Off", CMD_POWER_OFF))
        for port in device.inputs:
            if port not in device.feeds:
                continue  # nothing plugged in
            bridge.commands.append(
                BridgeCommand(hub_name(_input_name(house, device, port)), CMD_INPUT, port)
            )
        if device.role == ROLE_PROCESSOR or device_id in audio_devices:
            bridge.commands += [
                BridgeCommand("Volume Up", CMD_VOLUME_UP),
                BridgeCommand("Volume Down", CMD_VOLUME_DOWN),
                BridgeCommand("Mute", CMD_MUTE),
                # A fixed level an activity can start at (a step in the SofaBaton app).
                BridgeCommand("Volume 0", CMD_VOLUME_SET, "0"),
            ]
        if device.role == ROLE_SOURCE and _is_androidtv_remote(hass, device):
            bridge.commands += [BridgeCommand(n, CMD_KEY, k) for n, k in ANDROIDTV_KEYS]
        if bridge.commands:
            result.append(bridge)
    return result


def _is_androidtv_remote(hass: HomeAssistant | None, device: Device) -> bool:
    remote = device.entities.get("remote")
    if not remote:
        return False
    if hass is None:
        return False
    entry = er.async_get(hass).async_get(remote)
    return entry is not None and entry.platform == "androidtv"


def command_url(base: str, webhook_id: str, remote: str, bridge: BridgeDevice, cmd: BridgeCommand) -> str:
    query: dict[str, str] = {"r": remote, "d": bridge.device, "c": cmd.command}
    if bridge.output:
        query["o"] = bridge.output
    if cmd.arg:
        query["a"] = cmd.arg
    return f"{base.rstrip('/')}/api/webhook/{webhook_id}?{urlencode(query)}"


def parse_command(query: dict[str, str]) -> tuple[str, str, str | None, str, str | None]:
    """(remote, device, output, command, arg) from a webhook query, or ValueError."""
    remote = query.get("r") or ""
    device = query.get("d") or ""
    command = query.get("c") or ""
    if not device or command not in COMMANDS:
        raise ValueError(f"not a Theater Assistant hub command: {dict(query)}")
    return remote, device, query.get("o") or None, command, query.get("a") or None


NO_SNAPSHOT_TEXT = "No cached structural snapshot"


async def async_refresh_hub_cache(hass: HomeAssistant, hub_device: str) -> bool:
    """Run the Sofabaton X Control Panel's "Refresh all" for one hub.

    Sofabaton X has no action for it, so this reaches into its runtime module (the
    same calls its websocket command makes). Best effort: any change on its side
    makes this return False, and the caller falls back to telling the user."""
    try:
        runtime = importlib.import_module(f"custom_components.{SOFABATON_DOMAIN}.runtime")
        hub = await runtime._async_resolve_hub_from_data(hass, {"device": hub_device})
        if hub is None or runtime._hub_is_busy(hass, hub):
            return False
        _LOGGER.info("Hub %s has no cached snapshot: refreshing its cache", hub_device)
        await hub.async_refresh_hub_cache()
        store = await runtime._async_get_persistent_cache_store(hass)
        if store.enabled:
            await store.async_set_hub_cache(hub.entry_id, await hub.async_export_cache_state())
    except Exception as err:  # noqa: BLE001 - another integration's internals
        _LOGGER.warning("Could not refresh hub %s's cache by itself: %s", hub_device, err)
        return False
    return True


async def _call_hub(hass: HomeAssistant, service: str, data: dict[str, Any]) -> None:
    """A Sofabaton X write; its first write to a device just created fails once (stale cache).

    With no cached snapshot of the hub yet, the hub's cache is refreshed once first."""
    refreshed = False
    for attempt in range(4):
        try:
            await hass.services.async_call(SOFABATON_DOMAIN, service, data, blocking=True)
            return
        except HomeAssistantError as err:
            if NO_SNAPSHOT_TEXT in str(err):
                if not refreshed and await async_refresh_hub_cache(hass, data["device"]):
                    refreshed = True
                    continue
                raise HomeAssistantError(_with_hint(err)) from err
            if "changed on the hub" not in str(err) or attempt == 3:
                raise


def _hub_devices(hass: HomeAssistant, hub_device: str) -> dict[str, Any]:
    """The hub's devices by id, from the Sofabaton X index sensor of that hub."""
    registry = er.async_get(hass)
    for entry in er.async_entries_for_device(registry, hub_device):
        if entry.entity_id.startswith("sensor.") and entry.entity_id.endswith("_index"):
            state = hass.states.get(entry.entity_id)
            if state is not None:
                return dict(state.attributes.get("devices") or {})
    return {}


async def async_create_on_hub(
    hass: HomeAssistant,
    house: HouseConfig,
    remote: dict[str, Any],
    webhook_id: str,
    base_url: str,
) -> list[dict[str, Any]]:
    """Create (or bring up to date) the remote's virtual devices on its hub."""
    if SOFABATON_DOMAIN not in hass.config.components:
        raise HomeAssistantError("The Sofabaton X integration is not loaded")
    hub = remote["hub_device"]
    report: list[dict[str, Any]] = []
    bridges = bridge_devices(hass, house, remote["rooms"], remote.get("names"))
    # Never take over a device of another kind (an IR or Bluetooth device of the same name).
    clashes = [
        f"{b.name} ({b.key})"
        for b in bridges
        for v in _hub_devices(hass, hub).values()
        if v.get("name") == b.name and v.get("device_class") != "wifi_ip"
    ]
    if clashes:
        raise HomeAssistantError(
            "The hub already has a non-IP device named "
            + ", ".join(clashes)
            + ". Give these another name with set_remote's names option, e.g. names: {lr_fire_tv: LR Fire TV Power}"
        )
    for bridge in bridges:
        existing = {
            int(k): v
            for k, v in _hub_devices(hass, hub).items()
            if v.get("name") == bridge.name and v.get("device_class") == "wifi_ip"
        }
        if existing:
            device_id = min(existing)
            created = False
            on_hub = len(existing[device_id].get("commands") or [])
        else:
            first = bridge.commands[:CREATE_MAX]
            data: dict[str, Any] = {
                "device": hub,
                "device_name": bridge.name,
                "commands": [c.name for c in first],
            }
            if bridge.index(CMD_POWER_ON):
                data["power_on_command_id"] = bridge.index(CMD_POWER_ON)
                data["power_off_command_id"] = bridge.index(CMD_POWER_OFF)
            inputs = [i for i in bridge.input_ids if i <= CREATE_MAX]
            if inputs:
                data["input_command_ids"] = inputs
            await _call_hub(hass, "create_wifi_device", data)
            await hass.async_block_till_done()
            found = {
                int(k) for k, v in _hub_devices(hass, hub).items() if v.get("name") == bridge.name
            }
            if not found:
                raise HomeAssistantError(f"{bridge.name}: the hub did not report the new device")
            device_id = min(found)
            created = True
            on_hub = len(first)
        for index, cmd in enumerate(bridge.commands, start=1):
            data = {
                "device": hub,
                "device_id": device_id,
                "name": cmd.name,
                "url": command_url(base_url, webhook_id, remote["id"], bridge, cmd),
                "method": "POST",
            }
            if index <= on_hub:
                data["command_id"] = index  # overwrite in place
            # else: added as the next command, which is this index
            await _call_hub(hass, "set_wifi_command", data)
        report.append(
            {
                "name": bridge.name,
                "hub_device_id": device_id,
                "created": created,
                "commands": [c.name for c in bridge.commands],
                "inputs": [c.name for c in bridge.commands if c.command == CMD_INPUT],
            }
        )
        _LOGGER.info("Hub %s: %s %s (%d commands)", hub, "created" if created else "updated", bridge.name, len(bridge.commands))
    return report


# Checking a hub's activities (the sidebar panel's Remotes tab).
# In a Sofabaton X snapshot, an activity's POWER_ON / POWER_OFF macros are lists
# of steps; a delay is its own step (device 255) whose delay byte counts half-seconds.

STEP_POWER_ON = 198
STEP_INPUT = 197
STEP_POWER_OFF = 199
DELAY_DEVICE = 255
MIN_DELAY_HALF_SEC = 1  # 0.5 s: the hub drops an HTTP command sent straight after another

NO_SNAPSHOT_HINT = (
    "The Sofabaton X integration has no copy of this hub yet, and refreshing it from here "
    "did not work. In its Control Panel, select the hub and press Refresh all, then try again."
)


def check_activities(bundle: dict[str, Any], ours: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """Each activity's start and stop steps, and what needs a look.

    `ours`: hub device id -> {"name", "inputs" (bool), "commands" [names]} for this
    remote's Theater Assistant devices. Other devices (IR, Bluetooth) are listed but
    not checked: only Theater Assistant's are HTTP calls the hub can drop."""
    names = {
        int(d["device"]["device_id"]): d["device"].get("name") or str(d["device"]["device_id"])
        for d in bundle.get("devices") or []
        if isinstance(d.get("device"), dict) and d["device"].get("device_id") is not None
    }
    result = []
    for activity in bundle.get("activities") or []:
        info = activity.get("device") or {}
        macros = {m.get("name"): m.get("steps") or [] for m in activity.get("macros") or []}
        checked: dict[str, Any] = {
            "id": info.get("device_id"),
            "name": info.get("name"),
            "start": [],
            "stop": [],
            "warnings": [],
        }
        used = False
        for key, macro in (("start", "POWER_ON"), ("stop", "POWER_OFF")):
            steps = macros.get(macro) or []
            pending: str | None = None  # a sent Theater Assistant command not yet followed by a delay
            for step in steps:
                device_id = int(step.get("device_id", 0))
                if device_id == DELAY_DEVICE:
                    seconds = (step.get("delay") or 0) / 2
                    if checked[key]:
                        checked[key][-1]["delay"] = round(checked[key][-1].get("delay", 0) + seconds, 1)
                    if (step.get("delay") or 0) >= MIN_DELAY_HALF_SEC:
                        pending = None
                    continue
                command = int(step.get("command_id", 0))
                ta = ours.get(device_id)
                what = {STEP_POWER_ON: "Power On", STEP_INPUT: "Input", STEP_POWER_OFF: "Power Off"}.get(command)
                if what is None:
                    cmds = (ta or {}).get("commands") or []
                    what = cmds[command - 1] if ta and 0 < command <= len(cmds) else f"command {command}"
                sends = ta is not None and (command != STEP_INPUT or ta.get("inputs"))
                if ta is not None:
                    used = True
                if what == "Input" and ta is not None and not ta.get("inputs"):
                    what = "Input (none, sends nothing)"
                checked[key].append(
                    {"device": names.get(device_id, str(device_id)), "step": what, "ours": ta is not None, "delay": 0}
                )
                if sends:
                    if pending:
                        checked["warnings"].append(
                            f"{'Start' if key == 'start' else 'Stop'}: no delay between {pending} and "
                            f"{names.get(device_id, device_id)} {what}. Add at least 0.5 s, or the hub may drop it."
                        )
                    pending = f"{names.get(device_id, device_id)} {what}"
        checked["uses_theater_assistant"] = used
        result.append(checked)
    return result


async def async_check_remote(hass: HomeAssistant, house: HouseConfig, remote: dict[str, Any]) -> dict[str, Any]:
    """Read the remote's hub (Sofabaton X snapshot) and check its activities."""
    if SOFABATON_DOMAIN not in hass.config.components:
        raise HomeAssistantError("The Sofabaton X integration is not loaded")
    hub = remote["hub_device"]
    response = None
    for attempt in range(2):
        try:
            response = await hass.services.async_call(
                SOFABATON_DOMAIN, "export_snapshot", {"device": hub}, blocking=True, return_response=True
            )
            break
        except HomeAssistantError as err:
            if attempt == 0 and NO_SNAPSHOT_TEXT in str(err) and await async_refresh_hub_cache(hass, hub):
                continue
            raise HomeAssistantError(_with_hint(err)) from err
    bundle = (response or {}).get("bundle") or {}
    bridges = {b.name: b for b in bridge_devices(hass, house, remote["rooms"], remote.get("names"))}
    on_hub = _hub_devices(hass, hub)
    ours: dict[int, dict[str, Any]] = {}
    for key, value in on_hub.items():
        bridge = bridges.get(value.get("name"))
        if bridge is not None and value.get("device_class") == "wifi_ip":
            ours[int(key)] = {
                "name": bridge.name,
                "inputs": bool(bridge.input_ids),
                "commands": [c.name for c in bridge.commands],
            }
    on_hub_names = {v["name"] for v in ours.values()}
    return {
        "remote": remote["id"],
        "devices": [
            {"name": b.name, "on_hub": b.name in on_hub_names, "commands": [c.name for c in b.commands]}
            for b in bridges.values()
        ],
        "activities": check_activities(bundle, ours),
    }


def _with_hint(err: Exception) -> str:
    text = str(err)
    if "snapshot" in text.lower() or "cache" in text.lower():
        return f"{text}. {NO_SNAPSHOT_HINT}"
    return text
