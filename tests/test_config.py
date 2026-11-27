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
    room = next(r for r in config["rooms"] if r["id"] == "living_room")
    room["sources"].append("xbox")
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
    assert len(entry.subentries) == 14
    assert hass.states.get("media_player.ta_living_room") is not None

    with pytest.raises(ServiceValidationError, match="Not imported"):
        await hass.services.async_call(
            DOMAIN, "import_config", {"yaml": "rooms: [{id: x, name: X, display: nope}]"}, blocking=True
        )
    assert len(entry.subentries) == 14  # nothing changed
