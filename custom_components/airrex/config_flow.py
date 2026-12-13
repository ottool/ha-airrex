"""Einrichtung per Oberfläche."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AirrexAuthError, AirrexCloud, AirrexConnectionError, AirrexError
from .const import CONF_VERIFY_SSL_MODE, DOMAIN, SUPPORTED_MODEL_TYPES

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): str,
        vol.Required(CONF_PASSWORD): str,
    }
)


class AirrexConfigFlow(ConfigFlow, domain=DOMAIN):
    """Config Flow für Airrex."""

    VERSION = 1

    async def _validate(self, email: str, password: str) -> tuple[dict[str, str], dict[str, Any]]:
        errors: dict[str, str] = {}
        info: dict[str, Any] = {}
        cloud = AirrexCloud(async_get_clientsession(self.hass), email, password)
        try:
            await cloud.login()
            devices = await cloud.get_devices()
        except AirrexAuthError:
            errors["base"] = "invalid_auth"
        except AirrexConnectionError:
            errors["base"] = "cannot_connect"
        except AirrexError:
            _LOGGER.exception("Unerwarteter Fehler bei der Anmeldung")
            errors["base"] = "unknown"
        else:
            supported = [d for d in devices if d.model_type in SUPPORTED_MODEL_TYPES]
            if not supported:
                errors["base"] = "no_devices"
            info = {
                CONF_VERIFY_SSL_MODE: cloud.ssl_mode,
                "device_names": ", ".join(d.name for d in supported),
            }
        return errors, info

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            await self.async_set_unique_id(email.lower())
            self._abort_if_unique_id_configured()
            errors, info = await self._validate(email, user_input[CONF_PASSWORD])
            if not errors:
                return self.async_create_entry(
                    title=f"Airrex ({email})",
                    data={
                        CONF_EMAIL: email,
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                        CONF_VERIFY_SSL_MODE: info[CONF_VERIFY_SSL_MODE],
                    },
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            errors, info = await self._validate(entry.data[CONF_EMAIL], user_input[CONF_PASSWORD])
            if not errors:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                        CONF_VERIFY_SSL_MODE: info[CONF_VERIFY_SSL_MODE],
                    },
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )
