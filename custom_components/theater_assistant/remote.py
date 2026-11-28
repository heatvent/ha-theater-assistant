"""One remote per room: keys go to the remote of the source the room is watching."""

from __future__ import annotations

from collections.abc import Iterable
import logging
from typing import Any

from homeassistant.components.remote import RemoteEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TheaterConfigEntry
from .entity import TheaterEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TheaterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    engine = entry.runtime_data
    for room in engine.house.rooms:
        async_add_entities(
            [RoomRemote(engine, entry.entry_id, room)],
            config_subentry_id=engine.room_subentry.get(room),
        )


class RoomRemote(TheaterEntity, RemoteEntity):
    def __init__(self, engine, entry_id: str, room_id: str) -> None:
        super().__init__(engine, entry_id, room_id, "remote")
        self.entity_id = f"remote.{self.object_id('')}"
        self._attr_name = f"{engine.house.rooms[room_id].name} remote"

    @property
    def _room(self):
        return self.engine.house.rooms[self.room_id]

    @property
    def is_on(self) -> bool:
        return self.engine.traced(self.room_id).on

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        device, remote, why = self.engine.source_remote(self.room_id)
        return {
            "source_device": device.id if device else None,
            "source_remote": remote,
            **({"no_remote": why} if not remote else {}),
        }

    async def async_turn_on(self, activity: str | None = None, **kwargs: Any) -> None:
        if not self._room.default_source:
            raise HomeAssistantError(f"{self._room.name} has no sources")
        await self.engine.async_watch(self.room_id, self._room.default_source)

    async def async_turn_off(self, activity: str | None = None, **kwargs: Any) -> None:
        await self.engine.async_room_off(self.room_id)

    async def async_send_command(self, command: Iterable[str], **kwargs: Any) -> None:
        _device, remote, why = self.engine.source_remote(self.room_id)
        if not remote:
            _LOGGER.info("%s remote: nothing sent (%s)", self._room.name, why)
            return
        data: dict[str, Any] = {"command": list(command)}
        for key in ("num_repeats", "delay_secs", "hold_secs", "device"):
            if kwargs.get(key) is not None:
                data[key] = kwargs[key]
        await self.hass.services.async_call(
            "remote", "send_command", data, target={"entity_id": remote}, blocking=True
        )
