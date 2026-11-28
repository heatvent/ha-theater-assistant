"""One media player per room: source = watch, off = room off, volume = the room's audio."""

from __future__ import annotations

from homeassistant.components.media_player import (
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TheaterConfigEntry
from .const import SOURCE_OTHER
from .entity import TheaterEntity

_TRANSPORT = (
    MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.NEXT_TRACK
    | MediaPlayerEntityFeature.PREVIOUS_TRACK
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TheaterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    engine = entry.runtime_data
    for room in engine.house.rooms:
        async_add_entities(
            [RoomPlayer(engine, entry.entry_id, room)],
            config_subentry_id=engine.room_subentry.get(room),
        )


class RoomPlayer(TheaterEntity, MediaPlayerEntity):
    _attr_device_class = MediaPlayerDeviceClass.TV

    def __init__(self, engine, entry_id: str, room_id: str) -> None:
        super().__init__(engine, entry_id, room_id, "media_player")
        self.entity_id = f"media_player.{self.object_id('')}"
        self._attr_name = engine.house.rooms[room_id].name

    @property
    def _room(self):
        return self.engine.house.rooms[self.room_id]

    def _audio_entity(self) -> str | None:
        device = self.engine.house.devices[self._room.audio]
        return device.volume or device.main

    def _transport_entity(self) -> str | None:
        source = self.engine.traced(self.room_id).source
        device = self.engine.house.devices.get(source or "")
        if device is None:
            return None
        return device.transport or device.main

    @property
    def supported_features(self) -> MediaPlayerEntityFeature:
        features = (
            MediaPlayerEntityFeature.TURN_ON
            | MediaPlayerEntityFeature.TURN_OFF
            | MediaPlayerEntityFeature.SELECT_SOURCE
            | MediaPlayerEntityFeature.VOLUME_SET
            | MediaPlayerEntityFeature.VOLUME_STEP
            | MediaPlayerEntityFeature.VOLUME_MUTE
        )
        if transport := self._transport_entity():
            state = self.hass.states.get(transport)
            if state is None:
                features |= _TRANSPORT
            else:
                # Only what the source's player can do (PLAY and PAUSE make play/pause).
                features |= MediaPlayerEntityFeature(
                    int(state.attributes.get("supported_features") or 0) & int(_TRANSPORT)
                )
        return features

    @property
    def state(self) -> MediaPlayerState:
        return MediaPlayerState.ON if self.engine.traced(self.room_id).on else MediaPlayerState.OFF

    @property
    def source_list(self) -> list[str]:
        return [self.engine.house.source_name(s) for s in self._room.sources]

    @property
    def source(self) -> str | None:
        trace = self.engine.traced(self.room_id)
        if not trace.on:
            return None
        if trace.source is None:
            return None  # the TV is starting, or on its home screen
        if trace.source == SOURCE_OTHER:
            return "Other"
        return self.engine.house.source_name(trace.source)

    def _audio_attr(self, name: str):
        state = self.hass.states.get(self._audio_entity() or "")
        return state.attributes.get(name) if state else None

    @property
    def volume_level(self) -> float | None:
        return self._audio_attr("volume_level")

    @property
    def is_volume_muted(self) -> bool | None:
        return self._audio_attr("is_volume_muted")

    @property
    def extra_state_attributes(self) -> dict:
        trace = self.engine.traced(self.room_id)
        device, remote, _why = self.engine.source_remote(self.room_id)
        return {
            "room_state": self.engine.room_state(self.room_id),
            "path": trace.devices,
            "source_device": device.id if device else None,
            "source_remote": remote,
            "audio_entity": self._audio_entity(),
        }

    async def async_select_source(self, source: str) -> None:
        for source_id in self._room.sources:
            if self.engine.house.source_name(source_id) == source or source_id == source:
                await self.engine.async_watch(self.room_id, source_id)
                return
        raise HomeAssistantError(f"{source!r} is not a source of {self._room.name}")

    async def async_turn_on(self) -> None:
        if not self._room.default_source:
            raise HomeAssistantError(f"{self._room.name} has no sources")
        await self.engine.async_watch(self.room_id, self._room.default_source)

    async def async_turn_off(self) -> None:
        await self.engine.async_room_off(self.room_id)

    async def _forward(self, entity: str | None, service: str, data: dict | None = None) -> None:
        if not entity:
            raise HomeAssistantError(f"Nothing to send {service} to in {self._room.name}")
        await self.hass.services.async_call(
            "media_player", service, data or {}, target={"entity_id": entity}, blocking=True
        )

    async def async_set_volume_level(self, volume: float) -> None:
        await self._forward(self._audio_entity(), "volume_set", {"volume_level": volume})

    async def async_volume_up(self) -> None:
        await self._forward(self._audio_entity(), "volume_up")

    async def async_volume_down(self) -> None:
        await self._forward(self._audio_entity(), "volume_down")

    async def async_mute_volume(self, mute: bool) -> None:
        await self._forward(self._audio_entity(), "volume_mute", {"is_volume_muted": mute})

    async def async_media_play(self) -> None:
        await self._forward(self._transport_entity(), "media_play")

    async def async_media_pause(self) -> None:
        await self._forward(self._transport_entity(), "media_pause")

    async def async_media_play_pause(self) -> None:
        # The room is "on", not "playing": let the source's player decide.
        await self._forward(self._transport_entity(), "media_play_pause")

    async def async_media_next_track(self) -> None:
        await self._forward(self._transport_entity(), "media_next_track")

    async def async_media_previous_track(self) -> None:
        await self._forward(self._transport_entity(), "media_previous_track")
