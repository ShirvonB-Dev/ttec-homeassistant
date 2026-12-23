"""Config flow for T&TEC: email/password, then a verification code if T&TEC asks for one."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import TTECAuthError, TTECClient, TTECError, TTECTwoFactorRequired
from .const import CONF_ACCESS_TOKEN, CONF_CODE, CONF_EXPIRES_AT, CONF_REFRESH_TOKEN, DOMAIN

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema({vol.Required(CONF_EMAIL): str, vol.Required(CONF_PASSWORD): str})
CODE_SCHEMA = vol.Schema({vol.Required(CONF_CODE): str})
REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): str})


class TTECConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for T&TEC."""

    VERSION = 1

    def __init__(self) -> None:
        self._email: str = ""
        self._password: str = ""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._email = user_input[CONF_EMAIL].strip()
            self._password = user_input[CONF_PASSWORD]
            await self.async_set_unique_id(self._email.lower())
            self._abort_if_unique_id_configured()
            result = await self._try_login(None, "user", errors)
            if result:
                return result
        return self.async_show_form(step_id="user", data_schema=USER_SCHEMA, errors=errors)

    async def async_step_two_factor(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            result = await self._try_login(user_input[CONF_CODE].strip(), "two_factor", errors)
            if result:
                return result
        return self.async_show_form(
            step_id="two_factor",
            data_schema=CODE_SCHEMA,
            errors=errors,
            description_placeholders={"email": self._email},
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        self._email = entry_data[CONF_EMAIL]
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._password = user_input[CONF_PASSWORD]
            result = await self._try_login(None, "reauth_confirm", errors)
            if result:
                return result
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=REAUTH_SCHEMA,
            errors=errors,
            description_placeholders={"email": self._email},
        )

    async def _try_login(self, code: str | None, step_id: str, errors: dict[str, str]) -> ConfigFlowResult | None:
        """Log in; return a flow result, or None to re-show the current form with errors."""
        client = TTECClient(async_get_clientsession(self.hass))
        try:
            tokens = await client.login(self._email, self._password, code)
            accounts = await client.get_accounts()
        except TTECTwoFactorRequired:
            if code is None:
                return await self.async_step_two_factor()
            errors["base"] = "invalid_code"
            return None
        except TTECAuthError:
            errors["base"] = "invalid_auth"
            return None
        except TTECError as err:
            _LOGGER.warning("T&TEC login failed: %s", err)
            errors["base"] = "cannot_connect"
            return None
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error during T&TEC login")
            errors["base"] = "unknown"
            return None

        if not accounts:
            return self.async_abort(reason="no_usage_accounts")

        data = {
            CONF_EMAIL: self._email,
            CONF_PASSWORD: self._password,
            CONF_ACCESS_TOKEN: tokens.access_token,
            CONF_REFRESH_TOKEN: tokens.refresh_token,
            CONF_EXPIRES_AT: tokens.expires_at,
        }

        if self.source == SOURCE_REAUTH:
            entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
            if entry is None:
                return self.async_abort(reason="reauth_failed")
            self.hass.config_entries.async_update_entry(entry, data={**entry.data, **data})
            await self.hass.config_entries.async_reload(entry.entry_id)
            return self.async_abort(reason="reauth_successful")

        return self.async_create_entry(title=f"T&TEC ({self._email})", data=data)
