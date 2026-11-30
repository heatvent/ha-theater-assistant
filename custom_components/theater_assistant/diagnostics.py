"""Diagnostics: the config (an export you can import again), traces and the last runs."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from . import TheaterConfigEntry
from .store import house_dict


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: TheaterConfigEntry
) -> dict[str, Any]:
    engine = entry.runtime_data
    return {
        "config": house_dict(entry),
        "remotes": list(engine.remotes.values()),
        "house_runs": [run.as_dict() for run in engine.house_runs],
        "warnings": engine.house.warnings,
        "rooms": {
            room_id: {
                "state": engine.room_state(room_id),
                "trace": asdict(engine.trace(room_id)),
                "runs": [run.as_dict() for run in engine.history[room_id]],
            }
            for room_id in engine.house.rooms
        },
        "devices": {
            device_id: {
                "on": engine.device_on_reported(device),
                "rooms": engine.rooms_using(device_id),
                "external": engine.external_users_active(device),
                "degraded": engine.degraded_devices.get(device_id),
            }
            for device_id, device in engine.house.devices.items()
        },
    }
