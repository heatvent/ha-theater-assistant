"""Base entity: follows the engine, one device per room."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, ENTITY_PREFIX
from .engine import Engine


class TheaterEntity(Entity):
    _attr_should_poll = False
    # Names are "<room> <entity>": the device carries the room name.
    _attr_has_entity_name = True

    def __init__(self, engine: Engine, entry_id: str, room_id: str | None, key: str) -> None:
        self.engine = engine
        self.room_id = room_id
        scope = room_id or "house"
        self._attr_unique_id = f"{entry_id}_{scope}_{key}"
        if room_id:
            room = engine.house.rooms[room_id]
            info = DeviceInfo(
                identifiers={(DOMAIN, f"{entry_id}_{room_id}")},
                name=room.name,
                manufacturer="Theater Assistant",
                model="Room",
            )
            if via := engine.room_via.get(room_id):
                info["via_device_id"] = via
            self._attr_device_info = info
        else:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, entry_id)},
                name="Theater Assistant",
                manufacturer="Theater Assistant",
                model="House",
            )

    def object_id(self, key: str) -> str:
        return f"{ENTITY_PREFIX}{self.room_id}{'_' + key if key else ''}"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.engine.add_listener(self.async_write_ha_state))
