"""Config parsing, validation and import."""

from __future__ import annotations

import asyncio

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.theater_assistant.const import DOMAIN
from custom_components.theater_assistant.graph import make_plan
from custom_components.theater_assistant.model import ConfigError, parse_config

from .world import HOUSE_YAML, house_config


def test_example_house_parses() -> None:
    house = parse_config(house_config())
    assert set(house.rooms) == {"living_room", "theater", "bar"}
    assert house.rooms["bar"].audio == "bar_tv"
    plan = make_plan(house, "theater", "xbox")
    assert plan.devices == ["theater_tv", "theater_receiver", "xbox"]


def test_unknown_cable_end_is_refused() -> None:
    config = house_config()
    config["devices"][0]["inputs"]["hdmi_3"]["from"] = "nowhere"
    with pytest.raises(ConfigError, match="nowhere"):
        parse_config(config)


def test_one_output_feeding_two_inputs_is_refused() -> None:
    config = house_config()
    bar_tv = next(d for d in config["devices"] if d["id"] == "bar_tv")
    bar_tv["inputs"]["hdmi_3"]["from"] = "matrix.out_4"  # already feeds the LR receiver
    with pytest.raises(ConfigError, match="feeds both"):
        parse_config(config)


def test_unreachable_source_is_refused() -> None:
    config = house_config()
    lr_tv = next(d for d in config["devices"] if d["id"] == "lr_tv")
    lr_tv["room"]["sources"].append("xbox")
    with pytest.raises(ConfigError, match="can't reach"):
        parse_config(config)


async def test_import_replaces_the_config(hass: HomeAssistant, caplog, monkeypatch) -> None:
    import custom_components.theater_assistant as integration

    monkeypatch.setattr(integration, "RELOAD_DELAY", 0.05)
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, title="Theater Assistant")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.services.async_call(
        DOMAIN, "import_config", {"yaml": HOUSE_YAML.read_text()}, blocking=True, return_response=True
    )
    assert result == {"devices": 11, "rooms": 3, "activities": 1, "warnings": []}
    await asyncio.sleep(0.2)
    await hass.async_block_till_done()
    # Reloaded once, after the last item: never with half a house.
    assert "not usable" not in caplog.text
    assert len(entry.subentries) == 12  # one per device, plus the activity; rooms are worked out
    assert hass.states.get("media_player.ta_living_room") is not None

    with pytest.raises(ServiceValidationError, match="Not imported"):
        await hass.services.async_call(
            DOMAIN, "import_config", {"yaml": "devices: [{id: tv, name: TV, role: display, inputs: {h: {from: nope}}}]"}, blocking=True
        )
    assert len(entry.subentries) == 12  # nothing changed



def test_rooms_are_worked_out_from_areas() -> None:
    """No room settings at all: an area with a display is a room."""
    config = house_config()
    for device in config["devices"]:
        device.pop("room", None)
    house = parse_config(config)
    assert set(house.rooms) == {"living_room", "theater", "bar"}
    assert house.rooms["living_room"].name == "Living Room"
    assert house.rooms["living_room"].audio == "lr_receiver"
    assert house.rooms["bar"].audio == "bar_tv"  # no receiver: the TV's own speakers
    assert "media_rack" not in house.rooms  # no display there
    assert set(house.rooms["living_room"].sources) == {"lr_fire_tv", "theater_fire_tv", "blu_ray"}


def test_hidden_sources_and_area_names() -> None:
    config = house_config()
    lr_tv = next(d for d in config["devices"] if d["id"] == "lr_tv")
    lr_tv["room"] = {"hidden_sources": ["blu_ray"]}
    house = parse_config(config, area_name=lambda a: {"living_room": "Family Room"}.get(a))
    assert house.rooms["living_room"].name == "Family Room"
    assert "blu_ray" not in house.rooms["living_room"].sources


def test_two_displays_in_one_room_are_refused() -> None:
    config = house_config()
    bar_tv = next(d for d in config["devices"] if d["id"] == "bar_tv")
    bar_tv["room"] = {"id": "living_room"}
    with pytest.raises(ConfigError, match="two displays"):
        parse_config(config)


def test_v10_and_v11_give_the_same_house() -> None:
    import yaml as _yaml
    from pathlib import Path

    old = parse_config(_yaml.safe_load((Path(__file__).parent / "fixtures" / "house_v10.yaml").read_text()))
    new = parse_config(_yaml.safe_load(HOUSE_YAML.read_text()))
    for room_id in ("living_room", "theater", "bar"):
        a, b = old.rooms[room_id], new.rooms[room_id]
        assert (a.name, a.display, a.audio, a.sources, a.default_source) == (
            b.name, b.display, b.audio, b.sources, b.default_source
        ), room_id
    assert set(old.devices) == set(new.devices)



async def test_import_updates_devices_in_place(hass: HomeAssistant, monkeypatch) -> None:
    import custom_components.theater_assistant as integration

    monkeypatch.setattr(integration, "RELOAD_DELAY", 0.05)
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, title="Theater Assistant", version=2)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await hass.services.async_call(DOMAIN, "import_config", {"yaml": HOUSE_YAML.read_text()}, blocking=True)
    await asyncio.sleep(0.2)
    await hass.async_block_till_done()
    before = {s.unique_id: s.subentry_id for s in entry.subentries.values()}
    await hass.services.async_call(DOMAIN, "import_config", {"yaml": HOUSE_YAML.read_text()}, blocking=True)
    await asyncio.sleep(0.2)
    await hass.async_block_till_done()
    after = {s.unique_id: s.subentry_id for s in entry.subentries.values()}
    assert after == before  # same subentries: room entities aren't recreated



def test_a_wiring_loop_is_refused() -> None:
    config = house_config()
    lr_fire = next(d for d in config["devices"] if d["id"] == "lr_fire_tv")
    lr_fire["inputs"] = {"hdmi": {"source": "HDMI", "from": "lr_receiver.out"}}
    lr_receiver = next(d for d in config["devices"] if d["id"] == "lr_receiver")
    lr_receiver["outputs"] = ["out", "out_2"]
    lr_tv = next(d for d in config["devices"] if d["id"] == "lr_tv")
    lr_tv["inputs"]["hdmi_3"]["from"] = "lr_receiver.out_2"
    with pytest.raises(ConfigError, match="loop"):
        parse_config(config)
