"""Asks for the address of the live map."""
import aiohttp
import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_URL
from yarl import URL

from . import DOMAIN, ask


class FootprintMapFlow(ConfigFlow, domain=DOMAIN):
    async def _form(self, step: str, user_input: dict | None, before: str) -> ConfigFlowResult | str:
        errors = {}
        if user_input is not None:
            url = user_input[CONF_URL].strip().rstrip("/")
            try:
                if URL(url).scheme not in ("http", "https") or not URL(url).host:
                    raise ValueError
                await ask(self.hass, url, "plan")
                return url
            except ValueError:
                errors["base"] = "invalid_url"
            except (aiohttp.ClientError, TimeoutError):
                errors["base"] = "cannot_connect"
            before = url
        return self.async_show_form(step_id=step, data_schema=vol.Schema({vol.Required(CONF_URL, default=before): str}), errors=errors)

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        got = await self._form("user", user_input, "http://")
        return self.async_create_entry(title="Footprint Map", data={CONF_URL: got}) if isinstance(got, str) else got

    async def async_step_reconfigure(self, user_input: dict | None = None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        got = await self._form("reconfigure", user_input, entry.data[CONF_URL])
        return self.async_update_reload_and_abort(entry, data={CONF_URL: got}) if isinstance(got, str) else got
