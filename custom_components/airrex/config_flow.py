"""Einrichtung per Oberfläche."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AirrexAuthError, AirrexCloud, AirrexConnectionError, AirrexError
from .const import (
    CONF_VERIFY_SSL_MODE,
    DOMAIN,
    DEFAULT_CO_THRESHOLD,
    DEFAULT_EXT_HYSTERESIS,
    DEFAULT_MIN_OFF,
    DEFAULT_MIN_ON,
    OPT_CO_SENSOR,
    OPT_CO_THRESHOLD,
    OPT_LEARNING,
    OPT_MIN_OFF,
    OPT_MIN_ON,
    OPT_PRICE_SENSOR,
    OPT_CONTROL,
    OPT_BOOST_K,
    DEFAULT_BOOST_K,
    OPT_HOLD_ABOVE,
    DEFAULT_HOLD_ABOVE,
    CONTROL_THERMOSTAT,
    CONTROL_MANUAL_LO,
    OPT_OUTDOOR,
    FUEL_RATES,
    OPT_ALLOW_REMOTE_OFF,
    OPT_EXT_HYSTERESIS,
    OPT_EXT_SENSOR,
    OPT_RATE_HI,
    OPT_RATE_LO,
    OPT_TANK_CAPACITY,
    SUPPORTED_MODEL_TYPES,
    TANK_CAPACITY,
)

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

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return AirrexOptionsFlow()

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


SECTIONS = ("verbrauch", "thermostat", "sicherheit")


class AirrexOptionsFlow(OptionsFlow):
    """Alle Einstellungen an einem Ort, in Abschnitte gegliedert."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            # Abschnitte flach speichern
            data: dict[str, Any] = {}
            for key, value in user_input.items():
                if key in SECTIONS and isinstance(value, dict):
                    data.update(value)
                else:
                    data[key] = value
            return self.async_create_entry(data=data)

        default_lo, default_hi = FUEL_RATES["AH-500i"]
        default_tank = TANK_CAPACITY["AH-500i"]
        coordinator = getattr(self.config_entry, "runtime_data", None)
        if coordinator is not None and coordinator.devices:
            model = next(iter(coordinator.devices.values())).model
            default_lo, default_hi = FUEL_RATES.get(model or "", (default_lo, default_hi))
            default_tank = TANK_CAPACITY.get(model or "", default_tank)
        o = self.config_entry.options

        def entity(key: str, domains: list[str], device_class: list[str] | None = None):
            cfg: dict[str, Any] = {"domain": domains}
            if device_class:
                cfg["device_class"] = device_class
            return (
                vol.Optional(key, description={"suggested_value": o.get(key)}),
                selector.EntitySelector(selector.EntitySelectorConfig(**cfg)),
            )

        verbrauch = vol.Schema(
            {
                vol.Required(OPT_TANK_CAPACITY, default=o.get(OPT_TANK_CAPACITY, default_tank)): vol.All(
                    vol.Coerce(float), vol.Range(min=1, max=500)
                ),
                vol.Required(OPT_RATE_LO, default=o.get(OPT_RATE_LO, default_lo)): vol.All(
                    vol.Coerce(float), vol.Range(min=0, max=10)
                ),
                vol.Required(OPT_RATE_HI, default=o.get(OPT_RATE_HI, default_hi)): vol.All(
                    vol.Coerce(float), vol.Range(min=0, max=10)
                ),
                **dict([entity(OPT_PRICE_SENSOR, ["sensor"])]),
            }
        )
        thermostat = vol.Schema(
            {
                vol.Required(
                    OPT_CONTROL, default=o.get(OPT_CONTROL, CONTROL_THERMOSTAT)
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[CONTROL_THERMOSTAT, CONTROL_MANUAL_LO],
                        translation_key="control_mode",
                        mode=selector.SelectSelectorMode.LIST,
                    )
                ),
                vol.Required(OPT_BOOST_K, default=o.get(OPT_BOOST_K, DEFAULT_BOOST_K)): vol.All(
                    vol.Coerce(float), vol.Range(min=0, max=20)
                ),
                vol.Required(
                    OPT_HOLD_ABOVE, default=o.get(OPT_HOLD_ABOVE, DEFAULT_HOLD_ABOVE)
                ): vol.All(vol.Coerce(float), vol.Range(min=0, max=5)),
                **dict([entity(OPT_EXT_SENSOR, ["sensor", "climate"])]),
                **dict([entity(OPT_OUTDOOR, ["weather", "sensor"])]),
                vol.Required(
                    OPT_EXT_HYSTERESIS, default=o.get(OPT_EXT_HYSTERESIS, DEFAULT_EXT_HYSTERESIS)
                ): vol.All(vol.Coerce(float), vol.Range(min=0.1, max=5)),
                vol.Required(OPT_LEARNING, default=o.get(OPT_LEARNING, True)): bool,
                vol.Required(OPT_MIN_ON, default=o.get(OPT_MIN_ON, DEFAULT_MIN_ON)): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=120)
                ),
                vol.Required(OPT_MIN_OFF, default=o.get(OPT_MIN_OFF, DEFAULT_MIN_OFF)): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=120)
                ),
            }
        )
        sicherheit = vol.Schema(
            {
                **dict([entity(OPT_CO_SENSOR, ["binary_sensor", "sensor"])]),
                vol.Required(
                    OPT_CO_THRESHOLD, default=o.get(OPT_CO_THRESHOLD, DEFAULT_CO_THRESHOLD)
                ): vol.All(vol.Coerce(int), vol.Range(min=10, max=1000)),
                vol.Required(
                    OPT_ALLOW_REMOTE_OFF, default=o.get(OPT_ALLOW_REMOTE_OFF, False)
                ): bool,
            }
        )
        schema = vol.Schema(
            {
                vol.Required("verbrauch"): section(verbrauch, {"collapsed": False}),
                vol.Required("thermostat"): section(thermostat, {"collapsed": False}),
                vol.Required("sicherheit"): section(sicherheit, {"collapsed": False}),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
