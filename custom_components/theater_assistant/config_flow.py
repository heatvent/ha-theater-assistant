"""Config flow: one entry per house; devices and rooms are subentries.

v1 edits each device or room as one object (the YAML shape from the README).
Every change is checked against the whole house before it is saved.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import ObjectSelector

from .const import DOMAIN, SUBENTRY_DEVICE, SUBENTRY_ROOM
from .model import DEVICE_SCHEMA, ROOM_SCHEMA, ConfigError, parse_config
from .store import house_dict


class TheaterAssistantConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(title="Theater Assistant", data={})
        return self.async_show_form(step_id="user")

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_DEVICE: DeviceFlow, SUBENTRY_ROOM: RoomFlow}


class _ItemFlow(ConfigSubentryFlow):
    """Add or edit one device or room."""

    kind: str
    schema: vol.Schema

    async def _async_step(
        self, step_id: str, user_input: dict[str, Any] | None, current: dict[str, Any] | None
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"error": ""}
        if user_input is not None:
            item = user_input.get("config") or {}
            try:
                self.schema(item)
                house = house_dict(self._get_entry())
                key = f"{self.kind}s"
                others = [i for i in house[key] if not current or i.get("id") != current.get("id")]
                house[key] = [*others, item]
                parse_config(house)
            except (vol.Invalid, ConfigError) as err:
                errors["base"] = "invalid"
                placeholders["error"] = str(err)
            else:
                unique_id = f"{self.kind}_{item['id']}"
                if current is None:
                    return self.async_create_entry(
                        title=item["name"], data=item, unique_id=unique_id
                    )
                return self.async_update_and_abort(
                    self._get_entry(),
                    self._get_reconfigure_subentry(),
                    title=item["name"],
                    data=item,
                    unique_id=unique_id,
                )
        default = (user_input or {}).get("config") or current or {}
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {vol.Required("config", default=default): ObjectSelector()}
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._async_step("user", user_input, None)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        current = dict(self._get_reconfigure_subentry().data)
        return await self._async_step("reconfigure", user_input, current)


class DeviceFlow(_ItemFlow):
    kind = SUBENTRY_DEVICE
    schema = DEVICE_SCHEMA


class RoomFlow(_ItemFlow):
    kind = SUBENTRY_ROOM
    schema = ROOM_SCHEMA
