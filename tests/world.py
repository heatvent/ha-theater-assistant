"""A fake house: services that change entity states like the real devices do."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any

import yaml

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse

HOUSE_YAML = Path(__file__).parent.parent / "examples" / "house.yaml"

TV = {
    "living_room": "media_player.sony_xr_65a80j",
    "theater": "media_player.sony_xr_83a80l",
    "bar": "media_player.sony_xr_48a90k",
}
LR_RX = "media_player.living_room_receiver"
TH_RX = "media_player.theater_receiver"
MATRIX = "switch.gofanco_matrix_power"
OUT = {n: f"select.gofanco_matrix_output_{n}_source" for n in (1, 3, 4)}
LR_CUBE = "media_player.living_room_fire_tv"
TH_CUBE = "media_player.theater_fire_tv"
BD = "media_player.blu_ray_player"
BD_STATUS = "sensor.blu_ray_player_status"
LR_MUSIC = "media_player.living_room_speakers"
TH_MUSIC = "media_player.theater_speakers"
URI = {"FIRE TV": "extInput:mediaBox", "XBOX": "extInput:game", "PC": "extInput:video"}
TV_SOURCES = ["HDMI 1", "HDMI 2", "HDMI 3/ARC", "HDMI 4"]
TV_DELAY = 0.1


def fast_house() -> dict[str, Any]:
    """The example house with every delay at zero."""
    data = yaml.safe_load(HOUSE_YAML.read_text())

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key in list(node):
                if key in ("retry_delay", "settle", "wake_delay", "delay_before"):
                    node[key] = 0
                elif key in ("warmup", "timeout") and isinstance(node[key], (int, float)):
                    node[key] = 2
                else:
                    walk(node[key])
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    return data


class World:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.rx_uri: dict[str, str] = {LR_RX: "", TH_RX: ""}
        self.bd_wake_result = "on"  # or "half_on"

    def set(self, entity_id: str, state: str, **attrs: Any) -> None:
        old = self.hass.states.get(entity_id)
        merged = {**(dict(old.attributes) if old else {}), **attrs}
        self.hass.states.async_set(entity_id, state, merged)

    def setup(self) -> None:
        for tv in TV.values():
            self.set(tv, "off")
        for rx in (LR_RX, TH_RX):
            self.set(rx, "off", source="FIRE TV", sound_mode="Standard")
        self.set(MATRIX, "off")
        for n, sel in OUT.items():
            self.set(sel, "Theater Fire TV Cube" if n != 4 else "Living Room Fire TV Cube")
        for cube in (LR_CUBE, TH_CUBE):
            self.set(cube, "off")
            self.set(cube.replace("media_player", "remote"), "off")
        self.set(BD, "off", remote_control=False)
        self.set(BD_STATUS, "standby")
        for music in (LR_MUSIC, TH_MUSIC):
            self.set(music, "off", supported_features=256)  # TURN_OFF
        for player in ("media_player.living_room_speakers_ma", "media_player.living_room_str",
                       "media_player.theater_speakers_ma", "media_player.theater_str"):
            self.set(player, "idle", supported_features=0)  # can only be stopped
        self.set("select.x1s_hub_activity", "Fire TV")
        self.set("select.theater_x1s_hub_activity", "Powered Off")
        self.set("switch.retro_hi_fi", "off")
        self.set("switch.niles_spk_1", "off")
        self.set("input_select.whole_home_source", "Off")

    def register_services(self) -> None:
        """After the integration is set up: loading its platforms registers HA's own
        media_player and select services, which would replace these."""
        for domain in ("media_player", "switch", "select", "remote", "input_select"):
            for service in (
                "turn_on",
                "turn_off",
                "select_source",
                "select_sound_mode",
                "volume_mute",
                "select_option",
                "send_command",
                "media_stop",
                "volume_set",
                "media_play_pause",
                "unjoin",
                "volume_up",
                "volume_down",
            ):
                self.hass.services.async_register(domain, service, self._handle)
        for name, rx in (("living_room_receiver_playing", LR_RX), ("theater_receiver_playing", TH_RX)):
            self.hass.services.async_register(
                "rest_command",
                name,
                self._rest(rx),
                supports_response=SupportsResponse.OPTIONAL,
            )

    def _rest(self, rx: str):
        async def handle(call: ServiceCall) -> dict[str, Any]:
            self.calls.append(("rest_command", rx, {}))
            body = {"result": [[{"output": "extOutput:zone?zone=1", "uri": self.rx_uri[rx]}]]}
            return {"status": 200, "content": json.dumps(body)}

        return handle

    async def _handle(self, call: ServiceCall) -> None:
        entity_ids = call.data.get("entity_id") or []
        if isinstance(entity_ids, str):
            entity_ids = [entity_ids]
        data = {k: v for k, v in call.data.items() if k != "entity_id"}
        for entity_id in entity_ids:
            self.calls.append((f"{call.domain}.{call.service}", entity_id, data))
            self._apply(call.service, entity_id, data)

    def _apply(self, service: str, entity_id: str, data: dict[str, Any]) -> None:
        if service == "turn_on":
            if entity_id in TV.values():
                # Like a real TV: on first, its input list a moment later.
                self.set(entity_id, "on", source_list=None, source="HDMI 1")
                self.hass.loop.call_later(
                    TV_DELAY,
                    lambda: self.set(entity_id, self.state(entity_id), source_list=TV_SOURCES),
                )
            elif entity_id == BD:
                if self.bd_wake_result == "half_on":
                    self.set(BD, "on", remote_control=False)
                    self.set(BD_STATUS, "half_on")
                else:
                    self.set(BD, "idle", remote_control=True)
                    self.set(BD_STATUS, "on")
            elif entity_id in (LR_RX, TH_RX):
                self.set(entity_id, "on")
            else:
                self.set(entity_id, "on")
        elif service == "turn_off":
            if entity_id in TV.values():
                # Like a real TV: it reports off a moment after the command.
                self.hass.loop.call_later(
                    TV_DELAY, lambda: self.set(entity_id, "off", source_list=None)
                )
            elif entity_id == BD:
                self.set(BD, "off", remote_control=False)
                self.set(BD_STATUS, "standby")
            else:
                self.set(entity_id, "off")
        elif service == "select_source":
            self.set(entity_id, self.state(entity_id), source=data["source"])
            if entity_id in self.rx_uri:
                self.rx_uri[entity_id] = URI.get(data["source"], "")
        elif service == "select_sound_mode":
            self.set(entity_id, self.state(entity_id), sound_mode=data["sound_mode"])
        elif service == "volume_mute":
            self.set(entity_id, self.state(entity_id), is_volume_muted=data["is_volume_muted"])
        elif service == "volume_set":
            self.set(entity_id, self.state(entity_id), volume_level=data["volume_level"])
        elif service == "select_option":
            self.set(entity_id, data["option"])
        elif service == "media_stop":
            self.set(entity_id, "idle")

    def state(self, entity_id: str) -> str:
        state = self.hass.states.get(entity_id)
        return state.state if state else "unknown"

    def sent(self, service: str, entity_id: str | None = None) -> list[dict[str, Any]]:
        return [d for s, e, d in self.calls if s == service and entity_id in (None, e)]

    def order(self, *keys: tuple[str, str]) -> list[int]:
        """Index of the first call matching each (service, entity)."""
        result = []
        for service, entity_id in keys:
            result.append(
                next(i for i, (s, e, _d) in enumerate(self.calls) if s == service and e == entity_id)
            )
        return result

    def watching(self, room: str, cube_option: str | None, *, rx_input: str = "FIRE TV") -> None:
        """Put a room in a watching state without the integration (remote, Control4)."""
        self.set(TV[room], "on", source_list=TV_SOURCES, source="HDMI 3/ARC")
        self.set(MATRIX, "on")
        rx = {"living_room": LR_RX, "theater": TH_RX}.get(room)
        if rx:
            self.set(rx, "on", source=rx_input)
            self.rx_uri[rx] = URI.get(rx_input, "")
        out = {"living_room": 4, "theater": 3, "bar": 1}[room]
        if cube_option:
            self.set(OUT[out], cube_option)
        for cube, option in ((LR_CUBE, "Living Room Fire TV Cube"), (TH_CUBE, "Theater Fire TV Cube")):
            if cube_option == option:
                self.set(cube, "idle")


def house_config() -> dict[str, Any]:
    return deepcopy(fast_house())
