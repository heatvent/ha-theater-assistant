"""Room activity select: the room's sources plus Off."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TheaterConfigEntry
from .const import OPTION_OFF, SOURCE_OTHER
from .entity import TheaterEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TheaterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    engine = entry.runtime_data
    for room in engine.house.rooms:
        async_add_entities(
            [RoomActivity(engine, entry.entry_id, room)],
            config_subentry_id=engine.room_subentry.get(room),
        )


class RoomActivity(TheaterEntity, SelectEntity):
    _attr_icon = "mdi:remote-tv"

    def __init__(self, engine, entry_id: str, room_id: str) -> None:
        super().__init__(engine, entry_id, room_id, "activity")
        self.entity_id = f"select.{self.object_id('activity')}"
        self._attr_name = f"{engine.house.rooms[room_id].name} activity"

    @property
    def options(self) -> list[str]:
        room = self.engine.house.rooms[self.room_id]
        return [*(self.engine.house.source_name(s) for s in room.sources), OPTION_OFF]

    @property
    def current_option(self) -> str | None:
        trace = self.engine.traced(self.room_id)
        if not trace.on:
            return OPTION_OFF
        if trace.source in (None, SOURCE_OTHER):
            return None
        return self.engine.house.source_name(trace.source)

    async def async_select_option(self, option: str) -> None:
        if option == OPTION_OFF:
            await self.engine.async_room_off(self.room_id)
            return
        room = self.engine.house.rooms[self.room_id]
        for source in room.sources:
            if self.engine.house.source_name(source) == option:
                await self.engine.async_watch(self.room_id, source)
                return
