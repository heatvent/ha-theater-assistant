"""Base entity: follows the engine. Theater Assistant makes no devices of its own."""

from __future__ import annotations

from homeassistant.helpers.entity import Entity

from .const import ENTITY_PREFIX
from .engine import Engine


class TheaterEntity(Entity):
    _attr_should_poll = False
    # No device of its own: the room's entities sit under the TV's entry, and the
    # integration page stays a plain list of devices.
    _attr_has_entity_name = False

    def __init__(self, engine: Engine, entry_id: str, room_id: str | None, key: str) -> None:
        self.engine = engine
        self.room_id = room_id
        scope = room_id or "house"
        self._attr_unique_id = f"{entry_id}_{scope}_{key}"

    def object_id(self, key: str) -> str:
        return f"{ENTITY_PREFIX}{self.room_id}{'_' + key if key else ''}"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.engine.add_listener(self.async_write_ha_state))
