"""Airrex AH-500i / AH-900i über die REXNORDIC-Cloud."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import AirrexCoordinator

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.CLIMATE,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]

type AirrexConfigEntry = ConfigEntry[AirrexCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: AirrexConfigEntry) -> bool:
    coordinator = AirrexCoordinator(hass, entry)
    await coordinator.async_setup()
    entry.runtime_data = coordinator
    entry.async_on_unload(coordinator.async_shutdown)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await coordinator.async_config_entry_first_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AirrexConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_options_updated(hass: HomeAssistant, entry: AirrexConfigEntry) -> None:
    """Optionen geändert: Entitäten neu zeichnen (Werte werden live gelesen)."""
    entry.runtime_data.async_update_listeners()
