"""Diagnosedaten (Einstellungen > Geräte > Airrex > Diagnose herunterladen)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from . import AirrexConfigEntry

TO_REDACT = {CONF_EMAIL, CONF_PASSWORD, "wid", "serialno", "_id", "102"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AirrexConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "mqtt_connected": coordinator.mqtt_connected,
        "http_ssl_mode": coordinator.cloud.ssl_mode,
        "mqtt_ssl_mode": coordinator.mqtt.ssl_mode if coordinator.mqtt else None,
        "devices": [async_redact_data(d.as_dict(), TO_REDACT) for d in coordinator.devices.values()],
        "states": {
            mcu: {"timestamp": st.timestamp, "raw": async_redact_data(st.raw, TO_REDACT)}
            for mcu, st in coordinator.states.items()
        },
    }
