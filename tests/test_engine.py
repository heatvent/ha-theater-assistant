"""Watch, room off and release, against a fake house."""

from __future__ import annotations

import asyncio

import pytest
import voluptuous as vol

from pathlib import Path

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.theater_assistant import engine as engine_module
from custom_components.theater_assistant.const import DOMAIN, EVENT_ROOM_CHANGED
from custom_components.theater_assistant.engine import Engine

from .world import (
    BD,
    BD_STATUS,
    LR_CUBE,
    LR_MUSIC,
    LR_RX,
    MATRIX,
    OUT,
    TH_CUBE,
    TH_MUSIC,
    TH_RX,
    TV,
    World,
    house_config,
)


def entry_for(config: dict, version: int = 2) -> MockConfigEntry:
    """A config entry: one device subentry each (version 2), plus room subentries (1.0)."""
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        title="Theater Assistant",
        version=version,
        options={"activities": config.get("activities", [])},
        subentries_data=[
            *(
                {"data": d, "subentry_type": "device", "title": d["name"], "unique_id": f"device_{d['id']}"}
                for d in config["devices"]
            ),
            *(
                {"data": r, "subentry_type": "room", "title": r["name"], "unique_id": f"room_{r['id']}"}
                for r in config.get("rooms", [])
            ),
        ],
    )


@pytest.fixture
async def world(hass: HomeAssistant, monkeypatch):
    monkeypatch.setattr(engine_module, "POLL_INTERVAL", 0.01)
    monkeypatch.setattr(engine_module, "MUTE_RETRY_SEC", 0.01)
    monkeypatch.setattr(engine_module, "OUTSIDE_OFF_SEC", 0.02)
    monkeypatch.setattr(engine_module, "READBACK_SETTLE_SEC", 0.01)
    import custom_components.theater_assistant as integration

    monkeypatch.setattr(integration, "RELOAD_DELAY", 0.05)
    w = World(hass)
    w.setup()
    entry = entry_for(house_config())
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    w.register_services()
    w.entry = entry
    yield w
    await settle(hass)  # let the fake TVs' delayed state changes finish


async def settle(hass: HomeAssistant) -> None:
    await asyncio.sleep(0.25)
    await hass.async_block_till_done()


def engine(world: World) -> Engine:
    return world.entry.runtime_data


async def test_example_house_loads_with_entities(hass: HomeAssistant, world: World) -> None:
    assert engine(world).house.warnings == []
    for entity_id in (
        "media_player.ta_living_room",
        "sensor.ta_living_room_av_status",
        "select.ta_living_room_activity",
        "media_player.ta_theater",
        "media_player.ta_bar",
        "sensor.theater_assistant_devices",
    ):
        assert hass.states.get(entity_id) is not None, entity_id
    assert hass.states.get("media_player.ta_living_room").state == "off"
    assert hass.states.get("select.ta_living_room_activity").state == "Off"


async def test_plan_is_a_dry_run(hass: HomeAssistant, world: World) -> None:
    plan = await hass.services.async_call(
        DOMAIN, "plan", {"room": "Living Room", "source": "Blu-ray"}, blocking=True, return_response=True
    )
    assert plan["devices"] == ["lr_tv", "lr_receiver", "matrix", "blu_ray"]
    assert [(r["device"], r["output"], r["input"]) for r in plan["routes"]] == [
        ("lr_tv", None, "hdmi_3"),
        ("lr_receiver", "out", "fire_tv"),
        ("matrix", "out_4", "in_4"),
    ]
    assert plan["errors"] == []
    assert world.calls == []


async def test_watch_from_off(hass: HomeAssistant, world: World) -> None:
    world.set(OUT[4], "Sony 4K Blu-ray")
    await hass.services.async_call(
        DOMAIN, "watch", {"room": "living_room", "source": "lr_fire_tv"}, blocking=True
    )
    tv = TV["living_room"]
    # Matrix on before its output is set; TV on and on HDMI 3 before the receiver powers.
    matrix_on, route, tv_input, rx_on = world.order(
        ("switch.turn_on", MATRIX),
        ("select.select_option", OUT[4]),
        ("media_player.select_source", tv),
        ("media_player.turn_on", LR_RX),
    )
    assert matrix_on < route
    assert tv_input < rx_on
    assert world.sent("media_player.select_source", tv) == [{"source": "HDMI 3/ARC"}]
    assert world.sent("media_player.select_source", LR_RX) == [{"source": "FIRE TV"}]
    assert world.sent("media_player.select_sound_mode", LR_RX) == [
        {"sound_mode": "Auto Format Decoding for Movie"}
    ]
    assert world.sent("remote.send_command", "remote.living_room_fire_tv") == [{"command": "WAKEUP"}]
    assert world.state(OUT[4]) == "Living Room Fire TV Cube"
    await hass.async_block_till_done()
    assert hass.states.get("sensor.ta_living_room_av_status").state == "on"
    assert hass.states.get("media_player.ta_living_room").attributes["source"] == "Living Room Fire TV"


async def test_watch_again_sends_nothing_new(hass: HomeAssistant, world: World) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    world.set(LR_RX, "on", sound_mode="Auto Format Decoding for Movie")
    await engine(world).async_watch("living_room", "lr_fire_tv")
    assert world.sent("media_player.turn_on") == []
    assert world.sent("media_player.select_source") == []  # only if different
    assert world.sent("select.select_option") == []
    assert world.sent("media_player.select_sound_mode") == []


async def test_watch_takes_the_receiver_from_music(hass: HomeAssistant, world: World) -> None:
    world.set(LR_MUSIC, "playing")
    world.set(LR_RX, "on", source="FIRE TV")
    await engine(world).async_watch("living_room", "lr_fire_tv")
    assert world.sent("media_player.turn_off", LR_MUSIC) == [{}]
    # The songpal source said FIRE TV, but the API read-back did not: it was selected.
    assert world.sent("media_player.select_source", LR_RX) == [{"source": "FIRE TV"}]


async def test_switching_keeps_a_fire_tv_another_room_watches(
    hass: HomeAssistant, world: World
) -> None:
    world.watching("theater", "Theater Fire TV Cube")
    world.watching("living_room", "Theater Fire TV Cube")
    await engine(world).async_watch("living_room", "lr_fire_tv")
    assert world.sent("media_player.turn_off", TH_CUBE) == []
    assert world.state(TH_CUBE) == "idle"


async def test_switching_turns_off_the_old_fire_tv(hass: HomeAssistant, world: World) -> None:
    world.watching("living_room", "Theater Fire TV Cube")
    await engine(world).async_watch("living_room", "lr_fire_tv")
    assert world.sent("media_player.turn_off", TH_CUBE) == [{}]


async def test_room_off_releases_what_nobody_uses(hass: HomeAssistant, world: World) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    await engine(world).async_room_off("living_room")
    await settle(hass)
    for entity_id in (TV["living_room"], LR_RX, LR_CUBE, MATRIX):
        assert world.state(entity_id) == "off", entity_id
    # Display first, the matrix last.
    tv_off, matrix_off = world.order(("media_player.turn_off", TV["living_room"]), ("switch.turn_off", MATRIX))
    assert tv_off < matrix_off


async def test_room_off_keeps_shared_and_music(hass: HomeAssistant, world: World) -> None:
    world.watching("bar", "Living Room Fire TV Cube")
    world.watching("living_room", "Living Room Fire TV Cube")
    world.set(LR_MUSIC, "playing")
    await engine(world).async_room_off("living_room")
    await settle(hass)
    assert world.state(TV["living_room"]) == "off"
    assert world.state(LR_RX) == "on"  # music still has it
    assert world.state(LR_CUBE) == "idle"  # the Bar watches it
    assert world.state(MATRIX) == "on"  # the Bar's path goes through it


async def test_matrix_turns_off_when_no_path_uses_it(hass: HomeAssistant, world: World) -> None:
    world.watching("theater", None, rx_input="XBOX")
    world.watching("living_room", "Living Room Fire TV Cube")
    await engine(world).async_room_off("living_room")
    await settle(hass)
    assert world.state(TV["theater"]) == "on"
    assert world.state(MATRIX) == "off"  # the Theater on Xbox doesn't use it


async def test_rooms_turning_off_together_do_not_keep_each_other(
    hass: HomeAssistant, world: World
) -> None:
    world.watching("theater", "Theater Fire TV Cube")
    world.watching("bar", "Theater Fire TV Cube")
    await hass.services.async_call(DOMAIN, "all_off", {}, blocking=True)
    await settle(hass)
    assert world.state(TH_CUBE) == "off"
    assert world.state(MATRIX) == "off"


async def test_matrix_re_route_goes_before_the_cube_and_receiver(
    hass: HomeAssistant, world: World
) -> None:
    # Left on the Theater cube by an earlier watch: the matrix has to re-route, and
    # the cube (which wakes the receiver by CEC) and the receiver wait for it.
    world.set(OUT[4], "Theater Fire TV Cube")
    world.set(MATRIX, "on")
    await engine(world).async_watch("living_room", "lr_fire_tv")
    route, cube_on, rx_on = world.order(
        ("select.select_option", OUT[4]),
        ("media_player.turn_on", LR_CUBE),
        ("media_player.turn_on", LR_RX),
    )
    assert route < cube_on
    assert route < rx_on
    assert world.state(OUT[4]) == "Living Room Fire TV Cube"
    assert engine(world).room_state("living_room") == "on"


async def test_matrix_already_routed_does_not_hold_the_cube(
    hass: HomeAssistant, world: World
) -> None:
    world.set(MATRIX, "on")  # out_4 already on the LR cube (world default)
    await engine(world).async_watch("living_room", "lr_fire_tv")
    assert world.sent("select.select_option", OUT[4]) == []
    assert world.sent("media_player.turn_on", LR_CUBE)
    assert engine(world).room_state("living_room") == "on"


async def test_blu_ray_wakes_last(hass: HomeAssistant, world: World) -> None:
    await engine(world).async_watch("living_room", "blu_ray")
    tv_input, bd_on = world.order(
        ("media_player.select_source", TV["living_room"]), ("media_player.turn_on", BD)
    )
    assert tv_input < bd_on
    assert len(world.sent("media_player.turn_on", BD)) == 1
    assert engine(world).room_state("living_room") == "on"


async def test_half_on_blu_ray_is_degraded_not_retried(hass: HomeAssistant, world: World) -> None:
    world.bd_wake_result = "half_on"
    run = await engine(world).async_watch("living_room", "blu_ray")
    assert len(world.sent("media_player.turn_on", BD)) == 1
    assert run.degraded
    await hass.async_block_till_done()
    assert hass.states.get("sensor.ta_living_room_av_status").state == "degraded"


async def test_blu_ray_release_unroutes_and_waits_out_starting(
    hass: HomeAssistant, world: World
) -> None:
    world.watching("living_room", "Sony 4K Blu-ray")
    world.set(BD, "on", remote_control=False)
    world.set(BD_STATUS, "starting")
    await engine(world).async_room_off("living_room")
    # Un-routed to the park input right away; the off waits for "starting" to end.
    assert world.state(OUT[4]) == "Living Room Fire TV Cube"
    assert world.sent("media_player.turn_off", BD) == []
    world.set(BD_STATUS, "on")
    world.set(BD, "idle", remote_control=True)
    for _ in range(50):
        if world.sent("media_player.turn_off", BD):
            break
        await asyncio.sleep(0.02)
    assert world.sent("media_player.turn_off", BD) == [{}]


async def test_state_follows_outside_changes(hass: HomeAssistant, world: World) -> None:
    events = []
    hass.bus.async_listen(EVENT_ROOM_CHANGED, lambda e: events.append(e.data))
    world.watching("living_room", "Living Room Fire TV Cube")
    await hass.async_block_till_done()
    assert hass.states.get("media_player.ta_living_room").attributes["source"] == "Living Room Fire TV"
    # Someone picks the Theater Fire TV with the matrix's own remote.
    world.set(OUT[4], "Theater Fire TV Cube")
    await hass.async_block_till_done()
    assert hass.states.get("select.ta_living_room_activity").state == "Theater Fire TV"
    # And then a TV input that leads nowhere known.
    world.set(TV["living_room"], "on", source="HDMI 1")
    await hass.async_block_till_done()
    assert hass.states.get("media_player.ta_living_room").attributes["source"] == "Other"
    assert events[-1]["to"] == "other"


async def test_activity_mutes_the_bar(hass: HomeAssistant, world: World) -> None:
    await hass.services.async_call(DOMAIN, "activity", {"activity": "theater_bar_fire_tv"}, blocking=True)
    assert world.state(OUT[3]) == "Theater Fire TV Cube"
    assert world.state(OUT[1]) == "Theater Fire TV Cube"
    assert world.sent("media_player.volume_mute", TV["bar"]) == [{"is_volume_muted": True}]
    assert world.sent("media_player.volume_mute", TV["theater"]) == []


async def test_xbox_power_is_manual(hass: HomeAssistant, world: World) -> None:
    run = await engine(world).async_watch("theater", "xbox")
    assert any(s["device"] == "xbox" and s["result"] == "manual" for s in run.steps)
    assert world.state(MATRIX) == "off"  # the Xbox doesn't go through the matrix
    assert world.sent("media_player.select_source", "media_player.theater_receiver") == [
        {"source": "XBOX"}
    ]


async def test_tv_showing_the_receiver_name_still_traces(hass: HomeAssistant, world: World) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    world.set(TV["living_room"], "on", source="STR-AZ1000ES")
    await hass.async_block_till_done()
    assert hass.states.get("media_player.ta_living_room").attributes["source"] == "Living Room Fire TV"
    await engine(world).async_watch("living_room", "lr_fire_tv")
    assert world.sent("media_player.select_source", TV["living_room"]) == []


async def test_tv_without_an_input_keeps_the_last_path(hass: HomeAssistant, world: World) -> None:
    world.watching("bar", "Living Room Fire TV Cube")
    world.watching("living_room", "Living Room Fire TV Cube")
    await hass.async_block_till_done()
    # The Bar TV goes to its home screen: no source reported.
    world.set(TV["bar"], "on", source=None)
    await hass.async_block_till_done()
    assert hass.states.get("media_player.ta_bar").attributes["source"] == "Living Room Fire TV"
    # So the LR switching away does not turn off the cube the Bar was last on.
    await engine(world).async_watch("living_room", "theater_fire_tv")
    assert world.sent("media_player.turn_off", LR_CUBE) == []


async def test_tv_without_an_input_from_the_start_is_unknown(hass: HomeAssistant, world: World) -> None:
    world.set(TV["living_room"], "on", source=None)
    await hass.async_block_till_done()
    player = hass.states.get("media_player.ta_living_room")
    assert player.state == "on"
    assert player.attributes.get("source") is None
    assert hass.states.get("sensor.ta_living_room_av_status").state == "on"


async def test_pc_input_is_always_selected(hass: HomeAssistant, world: World) -> None:
    world.watching("theater", None, rx_input="PC")
    await engine(world).async_watch("theater", "plex_pc")
    assert world.sent("media_player.select_source", "media_player.theater_receiver") == [
        {"source": "PC"}
    ]


@pytest.mark.parametrize(("whole_home", "reset"), [("Retro Hi-Fi", True), ("Kitchen", False)])
async def test_watch_takes_the_theater_from_the_turntable(
    hass: HomeAssistant, world: World, whole_home: str, reset: bool
) -> None:
    world.watching("theater", None, rx_input="RETRO HIFI")
    world.set("switch.retro_hi_fi", "on")
    world.set("switch.niles_spk_1", "on")
    world.set("input_select.whole_home_source", whole_home)
    await engine(world).async_watch("theater", "xbox")
    assert world.state("switch.retro_hi_fi") == "off"
    assert world.state("switch.niles_spk_1") == "off"
    assert bool(world.sent("input_select.select_option")) is reset
    assert world.state("media_player.theater_receiver") == "on"


async def test_names_are_not_doubled(hass: HomeAssistant, world: World) -> None:
    names = {
        e: hass.states.get(e).attributes["friendly_name"]
        for e in (
            "media_player.ta_living_room",
            "sensor.ta_living_room_av_status",
            "select.ta_living_room_activity",
            "sensor.theater_assistant_devices",
        )
    }
    assert names == {
        "media_player.ta_living_room": "Living Room",
        "sensor.ta_living_room_av_status": "Living Room AV status",
        "select.ta_living_room_activity": "Living Room activity",
        "sensor.theater_assistant_devices": "Theater Assistant devices",
    }


async def test_run_shows_every_power_step(hass: HomeAssistant, world: World) -> None:
    world.set(LR_RX, "on")  # turned on by CEC before its turn
    run = await engine(world).async_watch("living_room", "lr_fire_tv")
    steps = {(s["device"], s["step"], s["result"]) for s in run.steps}
    assert ("lr_receiver", "power on", "already") in steps
    assert ("lr_fire_tv", "power on", "sent") in steps
    assert ("lr_fire_tv", "power on extra", "sent") in steps


async def test_assumed_devices_show_unknown_power(hass: HomeAssistant, world: World) -> None:
    devices = hass.states.get("sensor.theater_assistant_devices").attributes
    assert devices["xbox"]["on"] is None
    assert devices["plex_pc"]["on"] is False  # watched by binary_sensor.plex_pc (not set here)
    assert devices["lr_tv"]["on"] is False


async def test_never_powered_device_can_still_be_watched(hass: HomeAssistant, world: World) -> None:
    world.set("binary_sensor.plex_pc", "off")
    await hass.async_block_till_done()
    devices = hass.states.get("sensor.theater_assistant_devices").attributes
    assert devices["plex_pc"]["on"] is False
    world.set("binary_sensor.plex_pc", "on")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.theater_assistant_devices").attributes["plex_pc"]["on"] is True
    # It is still never powered.
    world.watching("theater", None, rx_input="PC")
    await engine(world).async_watch("theater", "plex_pc")
    await engine(world).async_room_off("theater")
    assert not [c for c in world.calls if "plex" in c[1]]



# 1.1: rooms worked out from devices


async def test_v10_entry_is_migrated(hass: HomeAssistant, monkeypatch) -> None:
    """A 1.0 entry (device + room subentries) folds each room into its display."""
    import yaml as _yaml

    monkeypatch.setattr(engine_module, "POLL_INTERVAL", 0.01)
    w = World(hass)
    w.setup()
    old = _yaml.safe_load((Path(__file__).parent / "fixtures" / "house_v10.yaml").read_text())
    entry = entry_for(old, version=1)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.version == 2
    types = {s.subentry_type for s in entry.subentries.values()}
    assert types == {"device", "activity"}  # rooms gone; the activity is its own entry
    lr_tv = next(s for s in entry.subentries.values() if s.data["id"] == "lr_tv")
    assert lr_tv.data["room"]["id"] == "living_room"
    assert lr_tv.data["room"]["sources"] == ["lr_fire_tv", "theater_fire_tv", "blu_ray"]
    assert hass.states.get("media_player.ta_living_room").attributes["source_list"] == [
        "Living Room Fire TV",
        "Theater Fire TV",
        "Blu-ray",
    ]


async def test_room_entities_sit_on_the_display(hass: HomeAssistant, world: World) -> None:
    entry = world.entry
    lr_tv = next(s for s in entry.subentries.values() if s.data["id"] == "lr_tv")
    registry = er.async_get(hass)
    for entity_id in (
        "media_player.ta_living_room",
        "sensor.ta_living_room_av_status",
        "select.ta_living_room_activity",
    ):
        assert registry.async_get(entity_id).config_subentry_id == lr_tv.subentry_id, entity_id
    assert registry.async_get("sensor.theater_assistant_devices").config_subentry_id is None
    # No device of its own: the page is just the device list. The room is the area.
    assert registry.async_get("media_player.ta_living_room").device_id is None
    assert registry.async_get("media_player.ta_living_room").area_id == "living_room"
    own = [
        d for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        if any(domain == DOMAIN for domain, _ in d.identifiers)
    ]
    assert own == []


async def test_titles_are_the_device_names(hass: HomeAssistant, world: World) -> None:
    titles = {s.data["id"]: s.title for s in world.entry.subentries.values()}
    assert titles["lr_receiver"] == "Living Room Receiver"
    assert titles["matrix"] == "HDMI Matrix"
    assert titles["xbox"] == "Xbox"


async def test_room_off_turns_off_everything_in_the_room(hass: HomeAssistant, world: World) -> None:
    """The C4 rule: a device in the room that isn't on the current path goes off too."""
    world.watching("living_room", "Living Room Fire TV Cube")
    world.set("media_player.lr_turntable_amp", "on")
    eng = engine(world)
    from custom_components.theater_assistant.model import Device

    eng.house.devices["lr_amp"] = Device(
        id="lr_amp",
        name="LR Amp",
        role="processor",
        entities={"main": "media_player.lr_turntable_amp"},
        power={"controller": "ha", "warmup": 1, "on_extra": []},
        inputs={},
        input_readback=None,
        input_policy={"only_if_different": True, "retries": 1, "retry_delay": 0, "timeout": 1},
        outputs={"out": {}},
        extras={},
        volume=None,
        transport=None,
        external_users=[],
        area="living_room",
    )
    eng._locks["lr_amp"] = asyncio.Lock()
    await eng.async_room_off("living_room")
    await settle(hass)
    assert world.state("media_player.lr_turntable_amp") == "off"
    assert world.state(LR_CUBE) == "off"


async def test_watching_a_source_that_is_off_is_degraded(hass: HomeAssistant, world: World) -> None:
    world.watching("theater", None, rx_input="PC")
    world.set("binary_sensor.plex_pc", "off")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.ta_theater_av_status").state == "degraded"
    world.set("binary_sensor.plex_pc", "on")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.ta_theater_av_status").state == "on"


async def test_old_room_and_house_devices_are_removed(hass: HomeAssistant, world: World) -> None:
    """Devices made by 1.0-1.1.3 go away; the entities stay, with the same ids."""
    entry = world.entry
    registry = dr.async_get(hass)
    old = registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, f"{entry.entry_id}_living_room")}, name="Living Room"
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(old.id) is None
    assert hass.states.get("media_player.ta_living_room") is not None


# Settings screens


async def _settings(hass: HomeAssistant, entry, device_id: str):
    sub = next(s for s in entry.subentries.values() if s.data["id"] == device_id)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "device"), context={"source": "reconfigure", "subentry_id": sub.subentry_id}
    )
    assert result["type"] == "form" and result["step_id"] == "reconfigure"
    return result


def _section(result, name: str) -> dict:
    for key, value in result["data_schema"].schema.items():
        if str(key) == name:
            return {str(k): k for k in value.schema.schema}
    return {}


def _answers(result, **changes) -> dict:
    """Every field at its current value, with some changed."""
    answers: dict = {}
    for key, value in result["data_schema"].schema.items():
        if hasattr(value, "schema"):
            answers[str(key)] = {
                str(k): k.default() for k in value.schema.schema if k.default is not vol.UNDEFINED
            }
        elif key.default is not vol.UNDEFINED:
            answers[str(key)] = key.default()
    for path, value in changes.items():
        part, _, field = path.partition("__")
        if field:
            answers.setdefault(part, {})[field.replace("_", " ")] = value
        else:
            answers[part] = value
    return answers



async def test_settings_page_renames(hass: HomeAssistant, world: World) -> None:
    result = await _settings(hass, world.entry, "lr_tv")
    assert "Living Room Fire TV" in result["description_placeholders"]["room"]
    assert _section(result, "outputs") == {}  # a TV is an endpoint
    answers = _answers(result)
    answers["name"] = "Family Room TV"
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], answers)
    assert result["type"] == "abort"
    sub = next(s for s in world.entry.subentries.values() if s.data["id"] == "lr_tv")
    assert sub.data["name"] == "Family Room TV"
    assert sub.data["inputs"]["hdmi_3"]["from"] == "lr_receiver"


async def test_inputs_show_each_input_once(hass: HomeAssistant, world: World) -> None:
    world.set(TV["living_room"], "on", source_list=["HDMI 1", "HDMI 2", "HDMI 3/ARC", "HDMI 4"])
    result = await _settings(hass, world.entry, "lr_tv")
    fields = _section(result, "inputs")
    assert "HDMI 3/ARC" in fields and "HDMI 3" not in fields
    assert fields["HDMI 3/ARC"].default() == "lr_receiver"
    assert fields["HDMI 1"].default() == "__none__"


async def test_a_cable_in_two_places_is_refused(hass: HomeAssistant, world: World) -> None:
    world.set(LR_RX, "on", source_list=["FIRE TV", "XBOX"])
    result = await _settings(hass, world.entry, "lr_receiver")
    answers = _answers(result)
    answers["inputs"]["XBOX"] = "xbox"  # already plugged into the Theater receiver
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], answers)
    assert result["errors"] == {"base": "invalid"}
    assert "feeds both" in result["description_placeholders"]["error"]


async def test_output_can_be_plugged_in_from_the_matrix(hass: HomeAssistant, world: World) -> None:
    """Setting the matrix's out 1 to the Bar TV's HDMI 1 writes the cable on the TV."""
    world.set(TV["bar"], "on", source_list=["HDMI 1", "HDMI 2", "HDMI 3", "HDMI 4"])
    result = await _settings(hass, world.entry, "matrix")
    outputs = _section(result, "outputs")
    assert outputs["out_1"].default() == "bar_tv|HDMI 3"
    answers = _answers(result)
    answers["outputs"]["out_1"] = "bar_tv|HDMI 1"
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], answers)
    assert result["type"] == "abort"
    bar = next(s for s in world.entry.subentries.values() if s.data["id"] == "bar_tv")
    feeds = {spec.get("source"): spec.get("from") for spec in bar.data["inputs"].values()}
    assert feeds.get("HDMI 1") == "matrix.out_1"
    assert feeds.get("HDMI 3") is None







def _demo_device(hass: HomeAssistant, name: str, entities: list[tuple[str, str]], area: str | None = None):
    other = MockConfigEntry(domain="demo")
    other.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("demo", name)}, name=name,
        manufacturer="Demo", model=f"{name} model",
    )
    if area:
        dr.async_get(hass).async_update_device(device.id, area_id=area)
    for domain, object_id in entities:
        er.async_get(hass).async_get_or_create(
            domain, "demo", object_id, device_id=device.id, config_entry=other, suggested_object_id=object_id
        )
    return device


async def _add(hass: HomeAssistant, entry, device_id: str):
    result = await hass.config_entries.subentries.async_init((entry.entry_id, "device"), context={"source": "user"})
    return await hass.config_entries.subentries.async_configure(result["flow_id"], {"ha_device": device_id})


async def test_add_a_tv_that_is_off_turns_it_on_to_read_it(hass: HomeAssistant, world: World, monkeypatch) -> None:
    from custom_components.theater_assistant import config_flow

    monkeypatch.setattr(config_flow, "READ_POLL", 0.01)
    device = _demo_device(hass, "Den TV", [("media_player", "den_tv")])
    world.set("media_player.den_tv", "off", device_class="tv")

    @callback
    def on_change(event) -> None:  # the TV reports its inputs once it's on
        new = event.data["new_state"]
        if new and new.state == "on" and not new.attributes.get("source_list"):
            world.set("media_player.den_tv", "on", source_list=["HDMI 1", "HDMI 2"])

    hass.bus.async_listen("state_changed", on_change)
    result = await _add(hass, world.entry, device.id)
    if result["type"] == "progress":
        await hass.async_block_till_done()
        result = await hass.config_entries.subentries.async_configure(result["flow_id"])
    assert result["type"] == "form" and result["step_id"] == "ports"
    assert world.sent("media_player.turn_on", "media_player.den_tv")
    assert set(_section(result, "inputs")) == {"HDMI 1", "HDMI 2"}
    assert _section(result, "outputs") == {}  # a TV: inputs only
    answers = _answers(result)
    answers["role"] = "display"
    answers["area"] = "den"
    answers["inputs"]["HDMI 1"] = "From receiver"
    answers["inputs"]["HDMI 2"] = ""
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], answers)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert world.sent("media_player.turn_off", "media_player.den_tv")  # back off again
    sub = next(s for s in world.entry.subentries.values() if s.data["id"] == "den_tv")
    assert sub.data["inputs"] == {"hdmi_1": {"source": "HDMI 1", "name": "From receiver"}}
    assert sub.data["model"] == "Demo Den TV model"


async def test_add_a_matrix_finds_its_outputs(hass: HomeAssistant, world: World) -> None:
    device = _demo_device(
        hass, "Little Matrix",
        [("select", "little_output_1_source"), ("select", "little_output_2_source"), ("switch", "little_power")],
        area="media_rack",
    )
    for n in (1, 2):
        world.set(f"select.little_output_{n}_source", "A", options=["A", "B"])
    world.set("switch.little_power", "on")
    result = await _add(hass, world.entry, device.id)
    assert result["step_id"] == "ports"
    assert set(_section(result, "inputs")) == {"A", "B"}
    assert set(_section(result, "outputs")) == {"out_1", "out_2"}
    answers = _answers(result)
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], answers)
    assert result["type"] == "create_entry"
    sub = next(s for s in world.entry.subentries.values() if s.data["id"] == "little_matrix")
    assert sub.data["role"] == "switch"
    assert sub.data["entities"] == {"power": "switch.little_power"}
    assert sub.data["outputs"]["out_1"]["select"] == "select.little_output_1_source"
    assert sub.data["inputs"]["a"] == {"option": "A"}


async def test_renaming_an_input_shows_in_the_dropdowns(hass: HomeAssistant, world: World) -> None:
    result = await _settings(hass, world.entry, "lr_receiver")
    answers = _answers(result)
    answers["names"]["Input: FIRE TV"] = "From matrix"
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], answers)
    assert result["type"] == "abort"
    result = await _settings(hass, world.entry, "lr_receiver")
    assert "From matrix (FIRE TV)" in _section(result, "inputs")
    result = await _settings(hass, world.entry, "matrix")
    labels = [o["label"] for o in _section(result, "outputs")["out_4"].default and
              next(v for k, v in result["data_schema"].schema.items() if str(k) == "outputs").schema.schema[
                  next(k for k in next(v for k, v in result["data_schema"].schema.items() if str(k) == "outputs").schema.schema if str(k) == "out_4")
              ].config["options"]]
    assert "Living Room Receiver › From matrix (FIRE TV)" in labels


# Panel data


async def test_panel_state_and_plan(hass: HomeAssistant, world: World, hass_ws_client) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    await hass.async_block_till_done()
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "theater_assistant/state"})
    msg = await client.receive_json()
    assert msg["success"]
    rooms = {r["id"]: r for r in msg["result"]["rooms"]}
    assert rooms["living_room"]["state"] == "on"
    assert rooms["living_room"]["source_name"] == "Living Room Fire TV"
    assert [d["id"] for d in rooms["living_room"]["path"]] == ["lr_tv", "lr_receiver", "matrix", "lr_fire_tv"]
    edges = msg["result"]["edges"]
    assert {"from": "matrix", "to": "lr_receiver", "active": True}.items() <= next(
        e for e in edges if e["from"] == "matrix" and e["to"] == "lr_receiver"
    ).items()
    await client.send_json({"id": 2, "type": "theater_assistant/plan", "room": "living_room", "source": "blu_ray"})
    msg = await client.receive_json()
    assert msg["success"]
    actions = {(s["device"], s["action"]) for s in msg["result"]["steps"]}
    assert ("Blu-ray", "turn on") in actions
    assert ("HDMI Matrix", "switch to Sony 4K Blu-ray (out 4)") in actions
    assert ("Living Room Fire TV", "turn off") in actions
    assert world.calls == []  # a dry run


# 1.2 setup improvements


async def test_export_round_trips(hass: HomeAssistant, world: World) -> None:
    result = await hass.services.async_call(DOMAIN, "export_config", {}, blocking=True, return_response=True)
    import yaml as _yaml

    from custom_components.theater_assistant.model import parse_config as _parse

    data = _yaml.safe_load(result["yaml"])
    assert {d["id"] for d in data["devices"]} >= {"lr_tv", "matrix", "plex_pc"}
    assert data["activities"][0]["id"] == "theater_bar_fire_tv"
    assert set(_parse(data).rooms) == {"living_room", "theater", "bar"}


async def test_export_and_import_carry_the_remotes(hass: HomeAssistant, world: World) -> None:
    import yaml as _yaml

    remote = {"id": "lr_remote", "name": "LR remote", "hub_device": "abc123", "rooms": ["living_room"]}
    hass.config_entries.async_update_entry(world.entry, options={**world.entry.options, "remotes": [remote]})
    result = await hass.services.async_call(DOMAIN, "export_config", {}, blocking=True, return_response=True)
    data = _yaml.safe_load(result["yaml"])
    assert data["remotes"] == [remote]
    hass.config_entries.async_update_entry(world.entry, options={**world.entry.options, "remotes": []})
    result = await hass.services.async_call(
        DOMAIN, "import_config", {"config": data}, blocking=True, return_response=True
    )
    await settle(hass)
    assert result["remotes"] == 1
    entry = hass.config_entries.async_get_entry(world.entry.entry_id)
    assert entry.options["remotes"] == [remote]


async def test_used_by_music_on_a_receiver(hass: HomeAssistant, world: World) -> None:
    result = await _settings(hass, world.entry, "theater_receiver")
    assert "music" in [str(k) for k in result["data_schema"].schema]
    answers = _answers(result)
    assert set(_section(result, "music")) == {"players"}
    answers["music"] = {"players": ["media_player.theater_speakers_ma"]}
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], answers)
    assert result["type"] == "abort"
    sub = next(s for s in world.entry.subentries.values() if s.data["id"] == "theater_receiver")
    players = [u["player"] for u in sub.data["external_users"] if u.get("player")]
    assert players == ["media_player.theater_speakers_ma"]  # replaced, not added to
    assert any(u["id"] == "turntable" for u in sub.data["external_users"])  # kept


async def test_power_by_sofabaton(hass: HomeAssistant, world: World) -> None:
    result = await _settings(hass, world.entry, "xbox")
    answers = _answers(result)
    answers["power"] = {
        "control": "sofabaton", "hub": "remote.theater_x1s_hub_remote",
        "hub_device": "Xbox", "hub_command": "PowerToggle", "monitor": "binary_sensor.xbox_console",
    }
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], answers)
    assert result["type"] == "abort"
    power = next(s for s in world.entry.subentries.values() if s.data["id"] == "xbox").data["power"]
    assert power["controller"] == "sofabaton"
    assert power["on"][0]["data"] == {"device": "Xbox", "command": "PowerToggle"}
    assert "binary_sensor.xbox_console" in power["state"]


async def test_add_a_multi_room_activity(hass: HomeAssistant, world: World) -> None:
    result = await hass.config_entries.subentries.async_init(
        (world.entry.entry_id, "activity"), context={"source": "user"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "name": "LR + Bar Fire TV",
            "source": "lr_fire_tv",
            "rooms": ["living_room", "bar"],
            "muted": ["bar"],
            "volume": {"Living Room": 35},
        },
    )
    assert result["type"] == "create_entry"
    sub = next(s for s in world.entry.subentries.values() if s.subentry_type == "activity" and s.data["id"] == "lr_bar_fire_tv")
    assert sub.data["members"] == [
        {"room": "living_room", "source": "lr_fire_tv", "mute": False, "volume": 0.35},
        {"room": "bar", "source": "lr_fire_tv", "mute": True},
    ]


async def test_repairs_notices(hass: HomeAssistant, world: World) -> None:
    from homeassistant.helpers import issue_registry as ir

    from custom_components.theater_assistant.model import parse_config as _parse
    from custom_components.theater_assistant.repairs import async_check

    config = house_config()
    bar_tv = next(d for d in config["devices"] if d["id"] == "bar_tv")
    bar_tv["inputs"]["hdmi_1"] = {"source": "HDMI 1", "name": "Spare"}
    xbox = next(d for d in config["devices"] if d["id"] == "xbox")
    xbox.pop("area")
    async_check(hass, _parse(config))
    await hass.async_block_till_done()
    issues = ir.async_get(hass)
    assert "Bar TV: Spare" in issues.async_get_issue(DOMAIN, "unconnected_input").translation_placeholders["items"]
    assert "Xbox" in issues.async_get_issue(DOMAIN, "device_without_area").translation_placeholders["items"]
    async_check(hass, _parse(house_config()))
    assert issues.async_get_issue(DOMAIN, "unconnected_input") is None  # cleared when fixed



# Music takes the room


async def _music_plays(hass: HomeAssistant, world: World, player: str) -> None:
    world.set(player, "playing")
    await hass.async_block_till_done()
    await asyncio.sleep(0.15)
    await hass.async_block_till_done()
    await settle(hass)


@pytest.fixture
def quick_music(monkeypatch):
    monkeypatch.setattr(engine_module, "MUSIC_DEBOUNCE_SEC", 0.05)


async def test_music_takes_the_living_room(hass: HomeAssistant, world: World, quick_music) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    await hass.async_block_till_done()
    await _music_plays(hass, world, "media_player.living_room_speakers")
    assert world.state(TV["living_room"]) == "off"
    assert world.state(LR_RX) == "on"  # the receiver stays with the music
    assert world.state(LR_CUBE) == "off"
    assert world.state("select.x1s_hub_activity") == "Powered Off"
    run = engine(world).history["living_room"][-1]
    assert (run.kind, run.source) == ("taken", "media_player.living_room_speakers")
    assert any(s["result"] == "kept" and "living_room_speakers" in s.get("detail", "") for s in run.steps)


async def test_a_music_blip_does_not_take_the_room(hass: HomeAssistant, world: World, quick_music) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    await hass.async_block_till_done()
    world.set("media_player.living_room_speakers", "playing")
    world.set("media_player.living_room_speakers", "idle")
    await asyncio.sleep(0.15)
    await hass.async_block_till_done()
    assert world.state(TV["living_room"]) == "on"


async def test_music_does_not_take_a_room_with_the_setting_off(hass: HomeAssistant, world: World, quick_music) -> None:
    world.watching("theater", "Theater Fire TV Cube")
    await hass.async_block_till_done()
    await _music_plays(hass, world, "media_player.theater_speakers")
    assert world.state(TV["theater"]) == "on"


async def test_watch_stops_a_player_that_cannot_turn_off(hass: HomeAssistant, world: World) -> None:
    world.set("media_player.living_room_speakers", "playing", supported_features=0)
    await engine(world).async_watch("living_room", "lr_fire_tv")
    assert world.sent("media_player.media_stop", "media_player.living_room_speakers") == [{}]


async def test_watch_unjoins_a_grouped_zone(hass: HomeAssistant, world: World) -> None:
    world.set(LR_MUSIC, "playing", group_members=["media_player.kitchen_speakers", LR_MUSIC],
              supported_features=256 | 524288)  # TURN_OFF | GROUPING
    run = await engine(world).async_watch("living_room", "lr_fire_tv")
    assert world.sent("media_player.unjoin", LR_MUSIC) == [{}]
    assert world.sent("media_player.turn_off", LR_MUSIC) == []
    assert world.sent("media_player.media_stop", LR_MUSIC) == []
    assert not run.degraded


async def test_watch_leaves_a_group_leader_playing(hass: HomeAssistant, world: World) -> None:
    world.set(LR_MUSIC, "playing", group_members=[LR_MUSIC, "media_player.kitchen_speakers"],
              supported_features=256 | 524288)
    run = await engine(world).async_watch("living_room", "lr_fire_tv")
    assert [c for c in world.calls if c[1] == LR_MUSIC] == []
    assert any(s["result"] == "left playing" for s in run.steps)


async def test_room_off_covers_the_last_watch_after_the_path_changed(hass: HomeAssistant, world: World) -> None:
    await engine(world).async_watch("theater", "theater_fire_tv")
    await settle(hass)
    world.set(TH_RX, "on", source="RETRO HIFI")  # the turntable moved the receiver
    await hass.async_block_till_done()
    assert "theater_fire_tv" not in engine(world).trace("theater").devices
    await engine(world).async_room_off("theater")
    await settle(hass)
    assert world.state(TH_CUBE) == "off"


# The SofaBaton hub (1.4)

TH_HUB = "select.theater_x1s_hub_activity"
LR_HUB = "select.x1s_hub_activity"


async def test_room_off_parks_the_hub(hass: HomeAssistant, world: World) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    await hass.async_block_till_done()
    run = await engine(world).async_room_off("living_room")
    assert world.state(LR_HUB) == "Powered Off"
    assert any(s["step"] == "hub off" and s["result"] == "sent" for s in run.steps)


async def test_a_tv_seen_off_parks_the_hub(hass: HomeAssistant, world: World, monkeypatch) -> None:
    monkeypatch.setattr(engine_module, "HUB_OFF_SEC", 0.05)
    world.watching("living_room", "Living Room Fire TV Cube")
    await hass.async_block_till_done()
    world.set(TV["living_room"], "off")
    await hass.async_block_till_done()
    await settle(hass)
    assert world.state(LR_HUB) == "Powered Off"
    assert engine(world).history["living_room"][-1].kind == "hub"


async def test_a_room_turned_off_outside_releases_its_path(hass: HomeAssistant, world: World) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    await hass.async_block_till_done()
    world.set(TV["living_room"], "off")
    await hass.async_block_till_done()
    await settle(hass)
    assert world.state(LR_CUBE) == "off"
    assert world.state(MATRIX) == "off"
    assert any(r.kind == "off seen" for r in engine(world).history["living_room"])


async def test_an_outside_off_keeps_what_another_room_uses(hass: HomeAssistant, world: World) -> None:
    world.watching("theater", "Theater Fire TV Cube")
    world.watching("living_room", "Theater Fire TV Cube")
    await hass.async_block_till_done()
    world.set(TV["living_room"], "off")
    await hass.async_block_till_done()
    await settle(hass)
    assert world.state(TH_CUBE) != "off"
    assert world.state(MATRIX) == "on"


async def test_an_outside_off_soon_after_our_off_still_counts(hass: HomeAssistant, world: World) -> None:
    """Off by Theater Assistant, on again, then off with the TV remote: released."""
    world.watching("living_room", "Living Room Fire TV Cube")
    await hass.async_block_till_done()
    await engine(world).async_room_off("living_room")
    await settle(hass)
    world.watching("living_room", "Living Room Fire TV Cube")
    await hass.async_block_till_done()
    world.set(TV["living_room"], "off")
    await hass.async_block_till_done()
    await settle(hass)
    assert world.state(LR_CUBE) == "off"
    assert world.state(MATRIX) == "off"


async def test_shared_equipment_nobody_uses_is_turned_off(hass: HomeAssistant, world: World, monkeypatch) -> None:
    monkeypatch.setattr(engine_module, "UNUSED_OFF_SEC", 0)
    world.set(MATRIX, "on")
    world.set(TH_CUBE, "idle")
    await hass.async_block_till_done()
    engine(world)._unused_tick()
    await settle(hass)
    assert world.state(MATRIX) == "off"
    assert world.state(TH_CUBE) == "off"
    assert engine(world).house_runs[-1].kind == "unused"


async def test_shared_equipment_in_use_is_left_on(hass: HomeAssistant, world: World, monkeypatch) -> None:
    monkeypatch.setattr(engine_module, "UNUSED_OFF_SEC", 0)
    world.watching("theater", "Theater Fire TV Cube")
    world.set(LR_CUBE, "idle")  # on, nothing watching it
    await hass.async_block_till_done()
    engine(world)._unused_tick()
    await settle(hass)
    assert world.state(MATRIX) == "on"
    assert world.state(TH_CUBE) != "off"
    assert world.state(LR_CUBE) == "off"


async def test_a_room_with_an_unreadable_path_keeps_what_it_could_use(
    hass: HomeAssistant, world: World, monkeypatch
) -> None:
    """The matrix doesn't answer (its outputs read unavailable) while the Theater is
    watched from another remote: the cube could be feeding it, so it stays on."""
    monkeypatch.setattr(engine_module, "UNUSED_OFF_SEC", 0)
    world.watching("theater", "Theater Fire TV Cube")
    for select in OUT.values():
        world.set(select, "unavailable")
    world.set(MATRIX, "unavailable")
    await hass.async_block_till_done()
    assert engine(world).trace("theater").uncertain
    assert engine(world).rooms_using("theater_fire_tv") == ["theater"]
    engine(world)._unused_tick()
    await settle(hass)
    assert world.state(TH_CUBE) != "off"
    assert all(run.kind != "unused" for run in engine(world).house_runs)


async def test_an_unavailable_tv_releases_nothing(hass: HomeAssistant, world: World) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    await hass.async_block_till_done()
    world.set(TV["living_room"], "unavailable")
    await hass.async_block_till_done()
    await settle(hass)
    assert world.state(LR_CUBE) != "off"
    assert world.state(MATRIX) == "on"


async def test_a_tv_back_on_keeps_the_hub(hass: HomeAssistant, world: World, monkeypatch) -> None:
    monkeypatch.setattr(engine_module, "HUB_OFF_SEC", 0.1)
    world.watching("living_room", "Living Room Fire TV Cube")
    await hass.async_block_till_done()
    world.set(TV["living_room"], "off")
    await hass.async_block_till_done()
    world.set(TV["living_room"], "on")
    await hass.async_block_till_done()
    await settle(hass)
    assert world.state(LR_HUB) == "Fire TV"


async def test_shared_hub_waits_for_the_bar(hass: HomeAssistant, world: World) -> None:
    world.watching("theater", "Theater Fire TV Cube")
    world.watching("bar", "Theater Fire TV Cube")
    world.set(TH_HUB, "Theater/Bar Fire TV")
    await hass.async_block_till_done()
    run = await engine(world).async_room_off("theater")
    assert world.state(TH_HUB) == "Theater/Bar Fire TV"
    assert any(s["step"] == "hub off" and s["result"] == "kept" for s in run.steps)
    await settle(hass)  # the Theater TV reports off
    run = await engine(world).async_room_off("bar")
    assert world.state(TH_HUB) == "Powered Off", run.steps


async def test_bar_leaves_a_theater_only_activity_alone(hass: HomeAssistant, world: World) -> None:
    world.watching("theater", "Theater Fire TV Cube")
    world.watching("bar", "Theater Fire TV Cube")
    world.set(TH_HUB, "Fire TV")
    await hass.async_block_till_done()
    await engine(world).async_room_off("bar")
    assert world.state(TH_HUB) == "Fire TV"
    await settle(hass)
    await engine(world).async_room_off("theater")  # the Bar doesn't use "Fire TV"
    assert world.state(TH_HUB) == "Powered Off"


# Sound mode (1.4)


async def test_receiver_on_by_itself_gets_its_sound_mode(hass: HomeAssistant, world: World, monkeypatch) -> None:
    monkeypatch.setattr(engine_module, "RECEIVER_ON_DELAY", 0.05)
    world.watching("living_room", "Living Room Fire TV Cube")
    world.set(LR_RX, "off", sound_mode="Multi Stereo")
    await hass.async_block_till_done()
    world.set(LR_RX, "on", source="FIRE TV")
    await hass.async_block_till_done()
    await settle(hass)
    assert world.sent("media_player.select_sound_mode", LR_RX) == [
        {"sound_mode": "Auto Format Decoding for Movie"}
    ]


async def test_receiver_on_for_music_keeps_its_mode(hass: HomeAssistant, world: World, monkeypatch) -> None:
    monkeypatch.setattr(engine_module, "RECEIVER_ON_DELAY", 0.05)
    world.watching("living_room", "Living Room Fire TV Cube")
    world.set(LR_RX, "off", sound_mode="Multi Stereo")
    world.set("media_player.living_room_speakers", "playing")
    await hass.async_block_till_done()
    world.set(LR_RX, "on", source="FIRE TV")
    await hass.async_block_till_done()
    await settle(hass)
    assert world.sent("media_player.select_sound_mode", LR_RX) == []


# Room remote and volume (1.4)


def _room_remote(hass: HomeAssistant, entity_id: str):
    """The entity itself: the fake house replaces HA's remote services."""
    return hass.data["entity_components"]["remote"].get_entity(entity_id)


async def test_room_remote_sends_to_the_source(hass: HomeAssistant, world: World) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    await hass.async_block_till_done()
    state = hass.states.get("remote.ta_living_room")
    assert state.state == "on"
    assert state.attributes["source_remote"] == "remote.living_room_fire_tv"
    assert hass.states.get("media_player.ta_living_room").attributes["source_device"] == "lr_fire_tv"
    await _room_remote(hass, "remote.ta_living_room").async_send_command(["DPAD_UP"])
    sent = world.sent("remote.send_command", "remote.living_room_fire_tv")
    assert sent and sent[-1]["command"] == ["DPAD_UP"]


async def test_room_remote_does_nothing_for_xbox(hass: HomeAssistant, world: World) -> None:
    world.watching("theater", None, rx_input="XBOX")
    await hass.async_block_till_done()
    state = hass.states.get("remote.ta_theater")
    assert state.attributes["source_device"] == "xbox"
    assert state.attributes["no_remote"] == "Xbox power is manual and it has no remote in Home Assistant"
    before = len(world.calls)
    await _room_remote(hass, "remote.ta_theater").async_send_command(["UP"])
    assert len(world.calls) == before


async def test_activity_start_volume(hass: HomeAssistant, world: World) -> None:
    await engine(world).async_watch("living_room", "lr_fire_tv", volume=0.3)
    assert world.sent("media_player.volume_set", LR_RX) == [{"volume_level": 0.3}]


# 1.4.1 fixes


def _music_on(world: World, room_id: str) -> None:
    eng = engine(world)
    eng.house.rooms[room_id].music_takes_tv_off = True
    eng._playing = eng._music_playing()


async def test_the_turntable_takes_the_theater(hass: HomeAssistant, world: World, quick_music) -> None:
    world.watching("theater", "Theater Fire TV Cube")
    world.set("switch.retro_hi_fi", "off")
    await hass.async_block_till_done()
    _music_on(world, "theater")
    world.set("switch.retro_hi_fi", "on")
    world.set(TH_RX, "on", source="RETRO HIFI")
    await hass.async_block_till_done()
    await asyncio.sleep(0.15)
    await hass.async_block_till_done()
    await settle(hass)
    run = engine(world).history["theater"][-1]
    assert (run.kind, run.source) == ("taken", "turntable"), run.steps
    assert world.state(TV["theater"]) == "off"
    assert world.state(TH_RX) == "on"
    assert world.state("switch.retro_hi_fi") == "on"  # the turntable keeps playing


async def test_watch_takes_a_paused_zone(hass: HomeAssistant, world: World) -> None:
    world.set(LR_MUSIC, "paused")
    await engine(world).async_watch("living_room", "lr_fire_tv")
    assert world.sent("media_player.turn_off", LR_MUSIC) == [{}]


async def test_watch_takes_an_idle_zone_still_grouped(hass: HomeAssistant, world: World) -> None:
    world.set(LR_MUSIC, "idle", group_members=[TH_MUSIC, LR_MUSIC], supported_features=256 | 524288)
    await engine(world).async_watch("living_room", "lr_fire_tv")
    assert world.sent("media_player.unjoin", LR_MUSIC) == [{}]


async def test_a_lone_idle_player_does_not_hold_the_receiver(hass: HomeAssistant, world: World) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    world.set("media_player.living_room_speakers", "idle", group_members=[])
    await engine(world).async_room_off("living_room")
    await settle(hass)
    assert world.state(LR_RX) == "off"


async def test_a_paused_zone_keeps_the_receiver_on(hass: HomeAssistant, world: World) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    world.set(LR_MUSIC, "paused")
    await engine(world).async_room_off("living_room")
    await settle(hass)
    assert world.state(LR_RX) == "on"


async def test_paused_music_resuming_takes_the_room(hass: HomeAssistant, world: World, quick_music) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    world.set("media_player.living_room_speakers", "paused")
    await hass.async_block_till_done()
    await _music_plays(hass, world, "media_player.living_room_speakers")
    assert engine(world).history["living_room"][-1].kind == "taken"


async def test_sound_mode_read_again_when_the_attribute_lags(
    hass: HomeAssistant, world: World, monkeypatch
) -> None:
    monkeypatch.setattr(engine_module, "EXTRA_VERIFY_SEC", 0.1)
    sent: list[str] = []
    real = world._apply

    def stale(service, entity_id, data):
        if service == "select_sound_mode":
            sent.append(data["sound_mode"])  # the receiver takes it; the attribute doesn't move
            return
        real(service, entity_id, data)

    monkeypatch.setattr(world, "_apply", stale)

    async def update_entity(call):
        if sent:
            world.set(TH_RX, world.state(TH_RX), sound_mode=sent[-1])

    hass.services.async_register("homeassistant", "update_entity", update_entity)
    run = await engine(world).async_watch("theater", "theater_fire_tv")
    steps = [s for s in run.steps if s["step"] == "sound_mode"]
    assert [s["result"] for s in steps] == ["sent"], steps
    assert sent == ["Auto Format Decoding for Movie"]


async def test_sound_mode_not_applied_is_said(hass: HomeAssistant, world: World, monkeypatch) -> None:
    monkeypatch.setattr(engine_module, "EXTRA_VERIFY_SEC", 0.1)
    real = world._apply
    monkeypatch.setattr(
        world, "_apply", lambda svc, e, d: None if svc == "select_sound_mode" else real(svc, e, d)
    )
    run = await engine(world).async_watch("theater", "theater_fire_tv")
    steps = [s for s in run.steps if s["step"] == "sound_mode"]
    assert steps[-1]["result"] == "not applied", steps
    assert len(world.sent("media_player.select_sound_mode", TH_RX)) == 2


async def test_activity_rooms_go_off_together_when_music_takes_one(
    hass: HomeAssistant, world: World, quick_music
) -> None:
    await hass.services.async_call(DOMAIN, "activity", {"activity": "theater_bar_fire_tv"}, blocking=True)
    await settle(hass)
    assert engine(world).activities_on == {"theater_bar_fire_tv": {"theater", "bar"}}
    _music_on(world, "theater")
    await _music_plays(hass, world, "media_player.theater_speakers")
    await settle(hass)
    await settle(hass)
    assert world.state(TV["theater"]) == "off"
    assert world.state(TV["bar"]) == "off"
    assert engine(world).activities_on == {}


async def test_a_room_that_left_the_activity_stays_on(
    hass: HomeAssistant, world: World, quick_music
) -> None:
    await hass.services.async_call(DOMAIN, "activity", {"activity": "theater_bar_fire_tv"}, blocking=True)
    await settle(hass)
    await engine(world).async_watch("bar", "lr_fire_tv")
    await settle(hass)
    assert engine(world).activities_on == {}
    _music_on(world, "theater")
    await _music_plays(hass, world, "media_player.theater_speakers")
    await settle(hass)
    assert world.state(TV["theater"]) == "off"
    assert world.state(TV["bar"]) == "on"


async def test_hub_holder_ignores_a_starting_room_on_another_activity(hass: HomeAssistant, world: World) -> None:
    eng = engine(world)
    eng.starting.add("bar")
    try:
        assert eng._hub_holder(TH_HUB, "Fire TV", "theater") is None
        assert eng._hub_holder(TH_HUB, "Theater/Bar Fire TV", "theater") == "Bar"
    finally:
        eng.starting.discard("bar")


async def test_room_player_play_pause_goes_to_the_source(hass: HomeAssistant, world: World) -> None:
    world.watching("living_room", "Living Room Fire TV Cube")
    world.set(LR_CUBE, "playing", supported_features=1 | 16384)  # PAUSE | PLAY
    await hass.async_block_till_done()
    player = hass.data["entity_components"]["media_player"].get_entity("media_player.ta_living_room")
    assert player.supported_features & 16384 and player.supported_features & 1
    assert not player.supported_features & 32  # no NEXT_TRACK on this source
    await player.async_media_play_pause()
    assert world.calls[-1][:2] == ("media_player.media_play_pause", LR_CUBE)


# The guard (1.4.2): a device turned off by something else right after a watch


async def test_a_receiver_turned_off_right_after_a_watch_comes_back(hass: HomeAssistant, world: World) -> None:
    await engine(world).async_watch("living_room", "lr_fire_tv")
    await settle(hass)
    before = len(world.sent("media_player.turn_on", LR_RX))
    world.set(LR_RX, "off")  # e.g. a music zone powering its receiver down late
    await hass.async_block_till_done()
    await settle(hass)
    await settle(hass)
    assert world.state(LR_RX) == "on"
    assert len(world.sent("media_player.turn_on", LR_RX)) == before + 1
    run = engine(world).history["living_room"][-1]
    assert run.kind == "kept on"
    assert any(s["result"] == "turned off by something else" for s in run.steps)
    # Only once: a second off is left alone.
    world.set(LR_RX, "off")
    await hass.async_block_till_done()
    await settle(hass)
    assert world.state(LR_RX) == "off"


async def test_the_guard_ends(hass: HomeAssistant, world: World, monkeypatch) -> None:
    monkeypatch.setattr(engine_module, "GUARD_SEC", 0.05)
    await engine(world).async_watch("living_room", "lr_fire_tv")
    await settle(hass)
    world.set(LR_RX, "off")
    await hass.async_block_till_done()
    await settle(hass)
    assert world.state(LR_RX) == "off"


async def test_room_off_is_not_undone_by_the_guard(hass: HomeAssistant, world: World) -> None:
    await engine(world).async_watch("living_room", "lr_fire_tv")
    await settle(hass)
    await engine(world).async_room_off("living_room")
    await settle(hass)
    await settle(hass)
    assert world.state(LR_RX) == "off"
    assert engine(world).history["living_room"][-1].kind == "off"


async def test_a_receiver_turned_off_during_the_watch_is_turned_back_on(
    hass: HomeAssistant, world: World, monkeypatch
) -> None:
    world.set(LR_MUSIC, "playing", group_members=["media_player.kitchen_speakers", LR_MUSIC],
              supported_features=256 | 524288)
    real = world._apply

    def late_off(service, entity_id, data):
        real(service, entity_id, data)
        if service == "unjoin":
            hass.loop.call_later(0.3, lambda: world.set(LR_RX, "off"))

    monkeypatch.setattr(world, "_apply", late_off)
    world.set(LR_RX, "on", source="FIRE TV")
    await engine(world).async_watch("living_room", "lr_fire_tv")
    await hass.async_block_till_done()
    await settle(hass)
    await settle(hass)
    assert world.state(LR_RX) == "on"


OUTLET = "switch.media_rack_blu_ray"


def _blu_ray_on_outlet(world: World) -> None:
    """The Blu-ray on a switched outlet: unavailable until the outlet is on."""
    power = engine(world).house.devices["blu_ray"].power
    power.update({"outlet": OUTLET, "outlet_boot": 0.2, "outlet_off_delay": 0})
    world.set(OUTLET, "off")
    world.set(BD, "unavailable")
    original = world._apply

    def apply(service, entity_id, data):
        original(service, entity_id, data)
        if entity_id == OUTLET and service == "turn_on":
            world.set(BD, "off", remote_control=False)
            world.set(BD_STATUS, "standby")
        elif entity_id == OUTLET and service == "turn_off":
            world.set(BD, "unavailable")

    world._apply = apply


async def test_outlet_is_powered_before_the_device(hass: HomeAssistant, world: World) -> None:
    _blu_ray_on_outlet(world)
    await hass.async_block_till_done()
    await engine(world).async_watch("living_room", "blu_ray")
    calls = [(c[0], c[1]) for c in world.calls]
    assert ("switch.turn_on", OUTLET) in calls
    assert calls.index(("switch.turn_on", OUTLET)) < calls.index(("media_player.turn_on", BD))
    assert world.state(BD) == "idle"


async def test_outlet_goes_off_once_the_device_is_off_and_unused(hass: HomeAssistant, world: World) -> None:
    _blu_ray_on_outlet(world)
    world.set(OUTLET, "on")
    world.set(BD, "off", remote_control=False)
    await hass.async_block_till_done()
    engine(world)._unused_tick()
    await settle(hass)
    assert world.state(OUTLET) == "off"
    assert engine(world).house_runs[-1].kind == "outlet"


async def test_outlet_stays_on_while_the_device_is_on(hass: HomeAssistant, world: World) -> None:
    _blu_ray_on_outlet(world)
    world.set(OUTLET, "on")
    world.set(BD, "idle", remote_control=True)
    await hass.async_block_till_done()
    engine(world)._unused_tick()
    await settle(hass)
    assert world.state(OUTLET) == "on"


async def test_keys_reach_the_requested_source_when_the_matrix_does_not_answer(
    hass: HomeAssistant, world: World
) -> None:
    """The matrix doesn't answer, so the path can't be read: the room's keys go to the
    Fire TV the latest watch asked for, until the room is turned off."""
    world.watching("living_room", "Living Room Fire TV Cube")
    for select in OUT.values():
        world.set(select, "unavailable")
    world.set(MATRIX, "unavailable")
    await hass.async_block_till_done()
    eng = engine(world)
    eng._last_known.pop("living_room", None)
    eng._traces.pop("living_room", None)
    eng.history["living_room"].clear()
    assert eng.traced("living_room").uncertain
    assert eng.source_remote("living_room")[1] is None
    eng.history["living_room"].append(engine_module.Run("living_room", "watch", "lr_fire_tv"))
    eng.history["living_room"].append(engine_module.Run("living_room", "hub", None))
    assert eng.source_remote("living_room")[1] == "remote.living_room_fire_tv"
    eng.history["living_room"].append(engine_module.Run("living_room", "off", None))
    assert eng.source_remote("living_room")[1] is None
