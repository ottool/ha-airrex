"""Airrex AH-500i / AH-900i über die REXNORDIC-Cloud."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.typing import ConfigType

from .const import (
    SERVICE_PREHEAT,
    SERVICE_PREHEAT_CANCEL,
    DEFAULT_REFUEL_LITERS,
    DOMAIN,
    SERVICE_REFUEL,
    SERVICE_RESET_LEARNING,
    SERVICE_SET_PRICE,
    SERVICE_SET_TANK,
)
from .coordinator import AirrexCoordinator

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.DATETIME,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

ATTR_DEVICE = "geraet"
ATTR_LITERS = "liter"
ATTR_PRICE = "preis_pro_liter"
ATTR_FULL = "voll"

REFUEL_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_DEVICE): cv.string,
        vol.Optional(ATTR_LITERS, default=DEFAULT_REFUEL_LITERS): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=200)
        ),
        vol.Optional(ATTR_PRICE): vol.All(vol.Coerce(float), vol.Range(min=0, max=20)),
        vol.Optional(ATTR_FULL, default=False): cv.boolean,
    }
)
SET_TANK_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_DEVICE): cv.string,
        vol.Required(ATTR_LITERS): vol.All(vol.Coerce(float), vol.Range(min=0, max=200)),
    }
)

SET_PRICE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_DEVICE): cv.string,
        vol.Required(ATTR_PRICE): vol.All(vol.Coerce(float), vol.Range(min=0, max=20)),
    }
)
DEVICE_SCHEMA = vol.Schema({vol.Optional(ATTR_DEVICE): cv.string})
PREHEAT_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_DEVICE): cv.string,
        vol.Required("warm_um"): cv.datetime,
        vol.Optional("temperatur"): vol.All(vol.Coerce(float), vol.Range(min=1, max=40)),
    }
)

type AirrexConfigEntry = ConfigEntry[AirrexCoordinator]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Aktionen für das Tankbuch registrieren."""

    def _find(call: ServiceCall) -> tuple[AirrexCoordinator, str]:
        coordinators: list[AirrexCoordinator] = [
            e.runtime_data
            for e in hass.config_entries.async_entries(DOMAIN)
            if e.state is ConfigEntryState.LOADED
        ]
        wanted = call.data.get(ATTR_DEVICE)
        if wanted:
            device = dr.async_get(hass).async_get(wanted)
            ids = {i[1] for i in device.identifiers if i[0] == DOMAIN} if device else {wanted}
            for coordinator in coordinators:
                for mcu_id in coordinator.devices:
                    if mcu_id in ids:
                        return coordinator, mcu_id
            raise ServiceValidationError(f"Airrex-Gerät {wanted} nicht gefunden")
        found = [(c, m) for c in coordinators for m in c.devices]
        if len(found) != 1:
            raise ServiceValidationError(
                "Mehrere oder keine Airrex-Geräte gefunden, bitte das Gerät angeben"
            )
        return found[0]

    async def _refuel(call: ServiceCall) -> None:
        coordinator, mcu_id = _find(call)
        coordinator.async_refuel(
            mcu_id,
            call.data[ATTR_LITERS],
            price=call.data.get(ATTR_PRICE),
            full=call.data[ATTR_FULL],
        )

    async def _set_tank(call: ServiceCall) -> None:
        coordinator, mcu_id = _find(call)
        coordinator.fuel.set_tank(mcu_id, call.data[ATTR_LITERS])
        coordinator.async_update_listeners()

    async def _set_price(call: ServiceCall) -> None:
        if not call.data.get(ATTR_DEVICE):
            # ohne Gerät: für alle Heizungen setzen
            for entry in hass.config_entries.async_entries(DOMAIN):
                if entry.state is ConfigEntryState.LOADED:
                    for mcu_id in entry.runtime_data.devices:
                        entry.runtime_data.fuel.set_price(mcu_id, call.data[ATTR_PRICE])
                    entry.runtime_data.async_update_listeners()
            return
        coordinator, mcu_id = _find(call)
        coordinator.fuel.set_price(mcu_id, call.data[ATTR_PRICE])
        coordinator.async_update_listeners()

    async def _reset_learning(call: ServiceCall) -> None:
        coordinator, mcu_id = _find(call)
        coordinator.learner.reset(mcu_id)
        coordinator.async_update_listeners()

    async def _preheat(call: ServiceCall) -> None:
        from homeassistant.util import dt as dt_util

        coordinator, mcu_id = _find(call)
        when = call.data["warm_um"]
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt_util.get_default_time_zone())
        coordinator.set_preheat(mcu_id, when.timestamp(), call.data.get("temperatur"))

    async def _preheat_cancel(call: ServiceCall) -> None:
        coordinator, mcu_id = _find(call)
        coordinator.set_preheat(mcu_id, None)

    hass.services.async_register(DOMAIN, SERVICE_PREHEAT, _preheat, schema=PREHEAT_SCHEMA)
    hass.services.async_register(
        DOMAIN, SERVICE_PREHEAT_CANCEL, _preheat_cancel, schema=DEVICE_SCHEMA
    )
    hass.services.async_register(DOMAIN, SERVICE_SET_PRICE, _set_price, schema=SET_PRICE_SCHEMA)
    hass.services.async_register(
        DOMAIN, SERVICE_RESET_LEARNING, _reset_learning, schema=DEVICE_SCHEMA
    )
    hass.services.async_register(DOMAIN, SERVICE_REFUEL, _refuel, schema=REFUEL_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SET_TANK, _set_tank, schema=SET_TANK_SCHEMA)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: AirrexConfigEntry) -> bool:
    coordinator = AirrexCoordinator(hass, entry)
    await coordinator.async_setup()
    entry.runtime_data = coordinator
    entry.async_on_unload(coordinator.async_shutdown)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await coordinator.async_config_entry_first_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.unsub_external = coordinator.async_track_external()
    coordinator.unsub_co = coordinator.async_track_co()
    if coordinator.co_alarm_now():
        for mcu_id in coordinator.devices:
            hass.async_create_task(coordinator.async_co_shutdown(mcu_id, "Alarm beim Start"))
    entry.async_on_unload(coordinator.async_start_preheat_timer())
    entry.async_on_unload(lambda: coordinator.unsub_external())
    entry.async_on_unload(lambda: coordinator.unsub_co())
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AirrexConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_options_updated(hass: HomeAssistant, entry: AirrexConfigEntry) -> None:
    """Optionen geändert: externen Fühler neu verfolgen, Entitäten neu zeichnen."""
    coordinator = entry.runtime_data
    coordinator.unsub_external()
    coordinator.unsub_external = coordinator.async_track_external()
    coordinator.unsub_co()
    coordinator.unsub_co = coordinator.async_track_co()
    coordinator.async_update_listeners()
    for mcu_id in coordinator.devices:
        hass.async_create_task(coordinator.async_regulate(mcu_id, force=True))
