"""Remembers each media player's input list while it is on.

Sony TVs report their inputs (`source_list`) only while they are on, so the
settings page would otherwise show none for a TV that is off.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers.storage import Store

from .const import DOMAIN

_KEY = "memory"
_SAVE_DELAY = 10


class InputMemory:
    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.inputs")
        self._lists: dict[str, list[str]] = {}

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self._lists = {k: list(v) for k, v in (data.get("source_lists") or {}).items()}

    def get(self, entity_id: str | None) -> list[str]:
        return list(self._lists.get(entity_id or "", []))

    @callback
    def remember(self, entity_id: str, items: list[Any] | None) -> None:
        items = [str(i) for i in items or [] if i]
        if items and self._lists.get(entity_id) != items:
            self._lists[entity_id] = items
            self._store.async_delay_save(lambda: {"source_lists": self._lists}, _SAVE_DELAY)

    @callback
    def remember_state(self, state: State | None) -> None:
        if state is not None and state.domain == "media_player":
            self.remember(state.entity_id, state.attributes.get("source_list"))


def memory(hass: HomeAssistant) -> InputMemory:
    return hass.data[DOMAIN][_KEY]


async def async_setup_memory(hass: HomeAssistant) -> None:
    mem = InputMemory(hass)
    await mem.async_load()
    hass.data.setdefault(DOMAIN, {})[_KEY] = mem
