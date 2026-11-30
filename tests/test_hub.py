"""SofaBaton bridge: virtual devices on a hub, and their commands."""

from __future__ import annotations

import asyncio

from homeassistant.core import HomeAssistant

from custom_components.theater_assistant import engine as engine_module
from custom_components.theater_assistant import hub as bridge
from custom_components.theater_assistant import webhook_id

from .test_engine import engine, settle, world  # noqa: F401  (fixture)
from .world import LR_CUBE, LR_MUSIC, LR_RX, MATRIX, OUT, TH_CUBE, TV, TV_SOURCES, World

REMOTE = "lr_remote"


def _use_remote(world: World, rooms: list[str]) -> None:
    engine(world).remotes = {REMOTE: {"id": REMOTE, "name": "LR remote", "rooms": rooms}}


async def _hub(world: World, device: str, command: str, arg: str | None = None, output: str | None = None) -> None:
    await engine(world).async_hub_command(REMOTE, device, output, command, arg)


async def test_living_room_virtual_devices(hass: HomeAssistant, world: World) -> None:
    devices = {d.key: d for d in bridge.bridge_devices(None, engine(world).house, ["living_room"])}
    assert list(devices)[0] == "matrix.out_4"  # the matrix comes first: route before power
    matrix = devices["matrix.out_4"]
    assert matrix.name == "Matrix Living Room"
    assert [c.name for c in matrix.commands] == [
        "Power On", "Power Off", "Theater Fire TV", "Living Room Fire TV", "Blu-ray",
    ]
    assert matrix.input_ids == [3, 4, 5]
    receiver = devices["lr_receiver"]
    assert [c.name for c in receiver.commands] == [
        "Power On", "Power Off", "FIRE TV", "Volume Up", "Volume Down", "Mute", "Volume 0",
    ]
    assert [c.command for c in devices["lr_tv"].commands][:2] == [bridge.CMD_POWER_ON, bridge.CMD_POWER_OFF]
    assert {"lr_fire_tv", "theater_fire_tv", "blu_ray"} <= set(devices)
    for bridge_device in devices.values():
        assert len(bridge_device.name) <= bridge.NAME_MAX


def test_hub_names_are_accepted_by_the_hub() -> None:
    assert bridge.hub_name("Plex PC (troubleshooting)") == "Plex PC troubleshoot"
    assert bridge.hub_name("Matrix → Living Room") == "Matrix Living Room"
    assert bridge.hub_name("Theater + Bar") == "Theater and Bar"


def test_command_url_round_trip() -> None:
    device = bridge.BridgeDevice("matrix.out_4", "Matrix Living Room", "matrix", "out_4")
    cmd = bridge.BridgeCommand("Blu-ray", bridge.CMD_INPUT, "in_4")
    url = bridge.command_url("http://ha.local", "hook", REMOTE, device, cmd)
    assert url.startswith("http://ha.local/api/webhook/hook?")
    query = dict(p.split("=") for p in url.split("?")[1].split("&"))
    assert bridge.parse_command(query) == (REMOTE, "matrix", "out_4", bridge.CMD_INPUT, "in_4")


async def test_hub_input_routes_the_matrix_output(hass: HomeAssistant, world: World) -> None:
    _use_remote(world, ["living_room"])
    world.set(MATRIX, "on")
    world.set(OUT[4], "Theater Fire TV Cube")
    await _hub(world, "matrix", bridge.CMD_INPUT, "in_2", "out_4")
    assert world.state(OUT[4]) == "Living Room Fire TV Cube"
    run = engine(world).history["living_room"][-1]
    assert run.kind == "hub"


async def test_hub_input_on_the_receiver_takes_it_from_music(hass: HomeAssistant, world: World) -> None:
    _use_remote(world, ["living_room"])
    world.set(LR_MUSIC, "playing")
    world.set(LR_RX, "on", source="FIRE TV")
    await _hub(world, "lr_receiver", bridge.CMD_INPUT, "fire_tv")
    assert world.sent("media_player.turn_off", LR_MUSIC) == [{}]
    assert world.sent("media_player.select_source", LR_RX) == [{"source": "FIRE TV"}]


async def test_hub_power_off_keeps_what_another_room_uses(
    hass: HomeAssistant, world: World, monkeypatch
) -> None:
    monkeypatch.setattr(engine_module, "HUB_OFF_SETTLE_SEC", 0.05)
    _use_remote(world, ["living_room"])
    world.watching("theater", "Theater Fire TV Cube")
    world.watching("living_room", "Theater Fire TV Cube")
    for device in ("lr_tv", "lr_receiver", "matrix", "theater_fire_tv"):
        await _hub(world, device, bridge.CMD_POWER_OFF)
    await asyncio.sleep(0.3)
    await settle(hass)
    assert world.state(TV["living_room"]) == "off"
    assert world.state(LR_RX) == "off"
    assert world.state(TV["theater"]) == "on"
    assert world.state(TH_CUBE) != "off"  # the Theater still watches it
    assert world.state(MATRIX) == "on"


async def test_hub_power_off_before_the_route_change_is_retried(
    hass: HomeAssistant, world: World, monkeypatch
) -> None:
    """The hub sends the old source's Power Off before the step that moves the room
    off it: kept at first, then released once the room no longer uses it."""
    monkeypatch.setattr(engine_module, "HUB_OFF_SETTLE_SEC", 0.05)
    _use_remote(world, ["living_room"])
    world.watching("living_room", "Living Room Fire TV Cube")
    await _hub(world, "lr_fire_tv", bridge.CMD_POWER_OFF)
    await asyncio.sleep(0.3)
    await settle(hass)
    assert world.state(LR_CUBE) != "off"  # still on the room's path
    await _hub(world, "matrix", bridge.CMD_INPUT, "in_4", "out_4")
    await settle(hass)
    assert world.state(OUT[4]) != "Living Room Fire TV Cube"
    assert world.state(LR_CUBE) == "off"


async def test_hub_power_off_turns_off_what_nothing_else_uses(
    hass: HomeAssistant, world: World, monkeypatch
) -> None:
    monkeypatch.setattr(engine_module, "HUB_OFF_SETTLE_SEC", 0.05)
    _use_remote(world, ["living_room"])
    world.watching("living_room", "Living Room Fire TV Cube")
    for device in ("matrix", "lr_tv", "lr_receiver", "lr_fire_tv"):
        await _hub(world, device, bridge.CMD_POWER_OFF)
    await asyncio.sleep(0.3)
    await settle(hass)
    assert world.state(TV["living_room"]) == "off"
    assert world.state(LR_RX) == "off"
    assert world.state(LR_CUBE) == "off"
    assert world.state(MATRIX) == "off"


async def test_hub_volume_and_mute_go_to_the_receiver(hass: HomeAssistant, world: World) -> None:
    _use_remote(world, ["living_room"])
    world.set(LR_RX, "on", is_volume_muted=False)
    await _hub(world, "lr_receiver", bridge.CMD_VOLUME_UP)
    await _hub(world, "lr_receiver", bridge.CMD_MUTE)
    assert len(world.sent("media_player.volume_up", LR_RX)) == 1
    assert world.sent("media_player.volume_mute", LR_RX) == [{"is_volume_muted": True}]


async def test_webhook_runs_the_command(hass: HomeAssistant, world: World, hass_client_no_auth) -> None:
    _use_remote(world, ["living_room"])
    world.set(MATRIX, "on")
    world.set(OUT[4], "Theater Fire TV Cube")
    client = await hass_client_no_auth()
    hook = webhook_id(world.entry)
    resp = await client.post(f"/api/webhook/{hook}?r={REMOTE}&d=matrix&o=out_4&c=input&a=in_2")
    assert resp.status == 200
    for _ in range(50):
        if world.state(OUT[4]) == "Living Room Fire TV Cube":
            break
        await asyncio.sleep(0.02)
    assert world.state(OUT[4]) == "Living Room Fire TV Cube"
    bad = await client.post(f"/api/webhook/{hook}?d=matrix&c=explode")
    assert bad.status == 400


async def test_names_override_the_hub_name(hass: HomeAssistant, world: World) -> None:
    devices = bridge.bridge_devices(
        None, engine(world).house, ["living_room"], {"lr_fire_tv": "LR Fire TV Power", "matrix.out_4": "Matrix LR"}
    )
    names = {d.key: d.name for d in devices}
    assert names["lr_fire_tv"] == "LR Fire TV Power"
    assert names["matrix.out_4"] == "Matrix LR"
    assert names["theater_fire_tv"] == "Theater Fire TV"


async def test_hub_commands_run_in_order(hass: HomeAssistant, world: World) -> None:
    """The TV's HDMI 3 (which waits for the TV to be ready) is done before the
    receiver's Power On that the hub sent right after it."""
    _use_remote(world, ["living_room"])
    first = hass.async_create_task(_hub(world, "lr_tv", bridge.CMD_INPUT, "hdmi_3"))
    await asyncio.sleep(0)
    second = hass.async_create_task(_hub(world, "lr_receiver", bridge.CMD_POWER_ON))
    await asyncio.gather(first, second)
    tv_input, rx_on = world.order(
        ("media_player.select_source", TV["living_room"]), ("media_player.turn_on", LR_RX)
    )
    assert tv_input < rx_on


async def test_hub_volume_does_not_wait_for_a_start(hass: HomeAssistant, world: World) -> None:
    _use_remote(world, ["living_room"])
    world.set(LR_RX, "on")
    lock = engine(world)._hub_locks.setdefault(REMOTE, asyncio.Lock())
    async with lock:  # a start in progress
        await asyncio.wait_for(_hub(world, "lr_receiver", bridge.CMD_VOLUME_UP), 1)
    assert len(world.sent("media_player.volume_up", LR_RX)) == 1


async def test_hub_power_on_does_not_wait_for_ready(hass: HomeAssistant, world: World) -> None:
    """Power On is sent and the hub's next command runs at once; the TV's input
    step is what waits for the TV to be ready."""
    _use_remote(world, ["living_room"])
    await _hub(world, "lr_tv", bridge.CMD_POWER_ON)
    await hass.async_block_till_done()  # the power-on is sent in the background
    assert world.state(TV["living_room"]) == "on"
    tv = hass.states.get(TV["living_room"])
    assert tv.attributes.get("source_list") is None  # not ready yet, and not waited for
    await _hub(world, "lr_tv", bridge.CMD_INPUT, "hdmi_3")
    assert world.sent("media_player.select_source", TV["living_room"])  # after it was ready


async def test_power_on_is_not_sent_twice_while_starting(hass: HomeAssistant, world: World) -> None:
    """A TV that reports "on" late: the input step waits instead of sending Power On again."""
    _use_remote(world, ["living_room"])
    await _hub(world, "lr_tv", bridge.CMD_POWER_ON)
    await hass.async_block_till_done()
    world.set(TV["living_room"], "off", source_list=None)  # not reporting on yet
    hass.loop.call_later(
        0.05, lambda: world.set(TV["living_room"], "on", source_list=["HDMI 1", "HDMI 2", "HDMI 3/ARC", "HDMI 4"])
    )
    await _hub(world, "lr_tv", bridge.CMD_INPUT, "hdmi_3")
    assert len(world.sent("media_player.turn_on", TV["living_room"])) == 1
    assert world.sent("media_player.select_source", TV["living_room"])


async def test_hub_volume_0_sets_the_level(hass: HomeAssistant, world: World) -> None:
    _use_remote(world, ["bar"])
    world.watching("bar", "Theater Fire TV Cube")
    await _hub(world, "bar_tv", bridge.CMD_VOLUME_SET, "0")
    assert world.sent("media_player.volume_set", TV["bar"]) == [{"volume_level": 0.0}]
    names = [c.name for d in bridge.bridge_devices(None, engine(world).house, ["bar"]) if d.key == "bar_tv" for c in d.commands]
    assert "Volume 0" in names


async def test_hub_volume_0_unmutes_a_muted_tv(hass: HomeAssistant, world: World) -> None:
    _use_remote(world, ["bar"])
    world.watching("bar", "Theater Fire TV Cube")
    # A TV that just came on may not report its mute state yet: unmute anyway.
    world.set(TV["bar"], "on", source_list=TV_SOURCES, source="HDMI 3/ARC", supported_features=8)  # VOLUME_MUTE
    await hass.async_block_till_done()
    await _hub(world, "bar_tv", bridge.CMD_VOLUME_SET, "0")
    assert world.sent("media_player.volume_set", TV["bar"]) == [{"volume_level": 0.0}]
    assert world.sent("media_player.volume_mute", TV["bar"]) == [{"is_volume_muted": False}]


def test_check_activities_finds_a_missing_delay() -> None:
    bundle = {
        "devices": [
            {"device": {"device_id": 1, "name": "Theater Fire TV"}},
            {"device": {"device_id": 7, "name": "Matrix Theater"}},
            {"device": {"device_id": 9, "name": "Theater TV"}},
            {"device": {"device_id": 13, "name": "Theater FTV Power"}},
        ],
        "activities": [
            {
                "device": {"device_id": 101, "name": "Fire TV"},
                "macros": [
                    {
                        "name": "POWER_ON",
                        "steps": [
                            {"device_id": 13, "command_id": 198},
                            {"device_id": 255, "command_id": 255, "delay": 1},
                            {"device_id": 13, "command_id": 197},  # no input: sends nothing
                            {"device_id": 7, "command_id": 198},
                            {"device_id": 255, "command_id": 255, "delay": 1},
                            {"device_id": 7, "command_id": 197},
                            {"device_id": 9, "command_id": 198},  # straight after the matrix input
                            {"device_id": 1, "command_id": 198},  # Bluetooth: not checked
                        ],
                    },
                    {"name": "POWER_OFF", "steps": [{"device_id": 9, "command_id": 199}]},
                ],
            }
        ],
    }
    ours = {
        7: {"name": "Matrix Theater", "inputs": True, "commands": []},
        9: {"name": "Theater TV", "inputs": True, "commands": []},
        13: {"name": "Theater FTV Power", "inputs": False, "commands": []},
    }
    [activity] = bridge.check_activities(bundle, ours)
    assert activity["name"] == "Fire TV"
    assert activity["uses_theater_assistant"]
    assert len(activity["warnings"]) == 1
    assert "Matrix Theater Input" in activity["warnings"][0]
    assert "Theater TV Power On" in activity["warnings"][0]
    assert activity["start"][0]["delay"] == 0.5
    assert activity["start"][1]["step"].startswith("Input (none")
    assert activity["stop"] == [{"device": "Theater TV", "step": "Power Off", "ours": True, "delay": 0}]


async def test_a_receiver_that_just_woke_is_read_again_before_selecting(
    hass: HomeAssistant, world: World, monkeypatch
) -> None:
    """Woken over HDMI, the receiver is on FIRE TV, but its API says nothing yet."""
    monkeypatch.setattr(engine_module, "READBACK_SETTLE_SEC", 0.1)
    _use_remote(world, ["living_room"])
    world.set(LR_RX, "on", source="FIRE TV")
    world.rx_uri[LR_RX] = ""  # the API isn't reporting the input yet
    await hass.async_block_till_done()

    async def api_catches_up() -> None:
        await asyncio.sleep(0.15)
        world.rx_uri[LR_RX] = "extInput:mediaBox"

    task = hass.async_create_task(api_catches_up())
    await _hub(world, "lr_receiver", bridge.CMD_INPUT, "fire_tv")
    await task
    assert world.sent("media_player.select_source", LR_RX) == []
    run = engine(world).history["living_room"][-1]
    assert any(s["result"] == "settled" for s in run.steps)


async def test_missing_hub_snapshot_refreshes_the_cache_once(hass: HomeAssistant, monkeypatch) -> None:
    from homeassistant.core import ServiceCall
    from homeassistant.exceptions import HomeAssistantError
    import pytest

    calls: list[str] = []
    refreshes: list[str] = []
    snapshot = {"ready": False}

    async def set_wifi_command(call: ServiceCall) -> None:
        calls.append(call.data["device"])
        if not snapshot["ready"]:
            raise HomeAssistantError("No cached structural snapshot is available yet.")

    async def refresh(_hass: HomeAssistant, hub_device: str) -> bool:
        refreshes.append(hub_device)
        snapshot["ready"] = True
        return True

    hass.services.async_register(bridge.SOFABATON_DOMAIN, "set_wifi_command", set_wifi_command)
    monkeypatch.setattr(bridge, "async_refresh_hub_cache", refresh)
    await bridge._call_hub(hass, "set_wifi_command", {"device": "hub1"})
    assert refreshes == ["hub1"]
    assert calls == ["hub1", "hub1"]

    # A refresh that does not work: the error tells the user what to press.
    snapshot["ready"] = False

    async def no_refresh(_hass: HomeAssistant, hub_device: str) -> bool:
        refreshes.append(hub_device)
        return False

    monkeypatch.setattr(bridge, "async_refresh_hub_cache", no_refresh)
    with pytest.raises(HomeAssistantError, match="Refresh all"):
        await bridge._call_hub(hass, "set_wifi_command", {"device": "hub1"})
    assert refreshes == ["hub1", "hub1"]


async def test_refresh_without_sofabaton_x_returns_false(hass: HomeAssistant) -> None:
    assert await bridge.async_refresh_hub_cache(hass, "hub1") is False
