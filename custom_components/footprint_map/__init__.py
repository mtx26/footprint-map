"""The live map of footprint-map inside Home Assistant: a card, and a way to the map that asks for Home Assistant's login.

The map has no password and is reached on the local network only. The browser never talks to it: the card asks Home
Assistant, which asks the map. So the card works wherever Home Assistant does, over HTTPS too.
"""
from http import HTTPStatus
from pathlib import Path

import aiohttp
from aiohttp import web
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.loader import async_get_integration

DOMAIN = "footprint_map"
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PATHS = {"page": "/", "plan": "/api/plan", "live": "/api/live", "journal": "/api/journal"}  # nothing else can be asked for


async def ask(hass: HomeAssistant, url: str, what: str, before: float | None = None) -> tuple[bytes, str]:
    """What the map answers, and its type. before: the visits of the journal before this time. Raises aiohttp.ClientError or TimeoutError."""
    timeout = aiohttp.ClientTimeout(total=10)
    async with async_get_clientsession(hass).get(url.rstrip("/") + PATHS[what], params={} if before is None else {"before": str(before)}, timeout=timeout, allow_redirects=False) as r:
        if r.status != HTTPStatus.OK:
            raise aiohttp.ClientError(f"the map answered {r.status}")
        return await r.read(), r.content_type


class MapView(HomeAssistantView):
    """The map, for those logged in."""

    url = "/api/footprint_map/{what}"
    name = "api:footprint_map"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(self, request: web.Request, what: str) -> web.Response:
        entries = self.hass.config_entries.async_loaded_entries(DOMAIN)
        if what not in PATHS or not entries:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        try:
            before = float(request.query["before"]) if what == "journal" and "before" in request.query else None
        except ValueError:
            return web.Response(status=HTTPStatus.BAD_REQUEST)
        try:
            body, kind = await ask(self.hass, entries[0].data[CONF_URL], what, before)
        except (aiohttp.ClientError, TimeoutError):
            return web.Response(status=HTTPStatus.BAD_GATEWAY)
        # As a page of its own it would run with the rights of Home Assistant's pages: the card alone shows it, in a sandbox.
        return web.Response(body=body, content_type="text/plain" if what == "page" else kind, charset="utf-8",
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    card = Path(__file__).parent / "card.js"
    await hass.http.async_register_static_paths([StaticPathConfig("/footprint_map/card.js", str(card), False)])
    add_extra_js_url(hass, f"/footprint_map/card.js?v={(await async_get_integration(hass, DOMAIN)).version}")
    hass.http.register_view(MapView(hass))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True
