"""Room status sensors and the house devices sensor."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TheaterConfigEntry
from .const import ROOM_STATES
from .entity import TheaterEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TheaterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    engine = entry.runtime_data
    for room in engine.house.rooms:
        async_add_entities(
            [RoomStatus(engine, entry.entry_id, room)],
            config_subentry_id=engine.room_subentry.get(room),
        )
    async_add_entities([DevicesSensor(engine, entry.entry_id, None, "devices")])


class RoomStatus(TheaterEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ROOM_STATES
    _attr_translation_key = "av_status"

    def __init__(self, engine, entry_id: str, room_id: str) -> None:
        super().__init__(engine, entry_id, room_id, "av_status")
        self.entity_id = f"sensor.{self.object_id('av_status')}"
        self._attr_name = f"{engine.house.rooms[room_id].name} AV status"

    @property
    def native_value(self) -> str:
        return self.engine.room_state(self.room_id)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        trace = self.engine.traced(self.room_id)
        history = self.engine.history[self.room_id]
        return {
            "source": trace.source,
            "path": trace.devices,
            "last_run": history[-1].as_dict() if history else None,
        }


class DevicesSensor(TheaterEntity, SensorEntity):
    _attr_icon = "mdi:video-input-hdmi"

    def __init__(self, engine, entry_id: str, room_id: None, key: str) -> None:
        super().__init__(engine, entry_id, None, key)
        self.entity_id = "sensor.theater_assistant_devices"
        self._attr_name = "Theater Assistant devices"

    @property
    def native_value(self) -> int:
        """How many devices are in use by a room."""
        return sum(1 for d in self.engine.house.devices if self.engine.rooms_using(d))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        engine = self.engine
        return {
            device.id: {
                "on": engine.device_on_reported(device),
                "rooms": engine.rooms_using(device.id),
                "external": engine.external_users_active(device),
                "assumed": not device.power.get("trusted", True) or device.never_power,
                **(
                    {"degraded": engine.degraded_devices[device.id]}
                    if device.id in engine.degraded_devices
                    else {}
                ),
            }
            for device in engine.house.devices.values()
        }
