"""The sidebar panel: registered for admins only, served from this integration's folder."""

from __future__ import annotations

from pathlib import Path

from homeassistant.core import HomeAssistant

from .const import DOMAIN

PANEL_URL = "theater-assistant"
STATIC_URL = f"/{DOMAIN}_static"
_WWW = Path(__file__).parent / "www"
_KEY = "panel"


async def async_register_panel(hass: HomeAssistant, version: str) -> None:
    """Add the sidebar panel, once. Skipped when the frontend isn't loaded (tests)."""
    if "frontend" not in hass.config.components:
        return
    data = hass.data.setdefault(DOMAIN, {})
    if data.get(_KEY):
        return
    from homeassistant.components import panel_custom
    from homeassistant.components.http import StaticPathConfig

    if not data.get("static"):
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL, str(_WWW), cache_headers=False)]
        )
        data["static"] = True
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL,
        webcomponent_name="theater-assistant-panel",
        sidebar_title="Theater Assistant",
        sidebar_icon="mdi:television-classic",
        module_url=f"{STATIC_URL}/panel.js?v={version}",
        require_admin=True,
    )
    data[_KEY] = True


def async_remove_panel(hass: HomeAssistant) -> None:
    data = hass.data.get(DOMAIN, {})
    if not data.get(_KEY):
        return
    from homeassistant.components import frontend

    frontend.async_remove_panel(hass, PANEL_URL)
    data[_KEY] = False
