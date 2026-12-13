"""Coordinator: hält die Cloud-Verbindung und den Zustand aller Geräte."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .api import (
    AirrexAuthError,
    AirrexCloud,
    AirrexConnectionError,
    AirrexDevice,
    AirrexError,
    AirrexMqtt,
    HeaterState,
    normalize_state,
)
from .const import (
    CMD_FAN_LEVEL,
    CMD_LOCK,
    CMD_MODE,
    CMD_OFF_TIMER,
    CMD_POWER,
    CMD_TEMP_DOWN,
    CMD_TEMP_UP,
    CONF_VERIFY_SSL_MODE,
    DOMAIN,
    K_CONFIG_TEMP,
    MAX_TEMP,
    MIN_TEMP,
    MODE_THERMOSTAT,
    POLL_INTERVAL_S,
    STALE_AFTER_S,
    SUPPORTED_MODEL_TYPES,
)

_LOGGER = logging.getLogger(__name__)

STEP_DELAY_S = 0.6


class AirrexCoordinator(DataUpdateCoordinator[dict[str, HeaterState]]):
    """Verwaltet Login, MQTT und Zustände."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=POLL_INTERVAL_S),
        )
        self.entry = entry
        self.cloud = AirrexCloud(
            async_get_clientsession(hass),
            entry.data[CONF_EMAIL],
            entry.data[CONF_PASSWORD],
            ssl_mode=entry.data.get(CONF_VERIFY_SSL_MODE),
        )
        self.devices: dict[str, AirrexDevice] = {}
        self.states: dict[str, HeaterState] = {}
        self.mqtt: AirrexMqtt | None = None
        self.mqtt_connected = False
        self._relogin_lock = asyncio.Lock()
        self._refresh_handles: dict[str, asyncio.TimerHandle] = {}
        self._temp_locks: dict[str, asyncio.Lock] = {}

    # ------------------------------------------------------------------
    # Start / Stopp
    # ------------------------------------------------------------------

    async def async_setup(self) -> None:
        try:
            await self.cloud.login()
            devices = await self.cloud.get_devices()
        except AirrexAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AirrexError as err:
            raise ConfigEntryNotReady(str(err)) from err

        for dev in devices:
            if dev.model_type in SUPPORTED_MODEL_TYPES:
                self.devices[dev.mcu_id] = dev
            else:
                _LOGGER.info(
                    "Gerät %s (%s, Typ %s) wird nicht unterstützt und übersprungen",
                    dev.name,
                    dev.model_name,
                    dev.model_type,
                )
        if not self.devices:
            _LOGGER.warning("Keine unterstützten Airrex-Geräte im Konto gefunden")

        self.mqtt = AirrexMqtt(
            self.cloud.email,
            self.cloud.mqtt_password or "",
            list(self.devices),
            on_message=self._mqtt_message,
            on_connection=self._mqtt_connection,
            on_auth_failed=self._mqtt_auth_failed,
        )
        try:
            await self.hass.async_add_executor_job(self.mqtt.connect)
        except AirrexAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AirrexError as err:
            raise ConfigEntryNotReady(str(err)) from err
        self.mqtt_connected = True

        # Gefundene TLS-Variante merken, damit beim nächsten Start nicht probiert wird
        if self.cloud.ssl_mode and self.cloud.ssl_mode != self.entry.data.get(
            CONF_VERIFY_SSL_MODE
        ):
            self.hass.config_entries.async_update_entry(
                self.entry,
                data={**self.entry.data, CONF_VERIFY_SSL_MODE: self.cloud.ssl_mode},
            )

    async def async_shutdown(self) -> None:
        for handle in self._refresh_handles.values():
            handle.cancel()
        self._refresh_handles.clear()
        if self.mqtt is not None:
            await self.hass.async_add_executor_job(self.mqtt.disconnect)
            self.mqtt = None
        await super().async_shutdown()

    # ------------------------------------------------------------------
    # Polling
    # ------------------------------------------------------------------

    async def _async_update_data(self) -> dict[str, HeaterState]:
        if self.mqtt is not None and self.mqtt.connected:
            for mcu_id in self.devices:
                try:
                    await self.hass.async_add_executor_job(self.mqtt.request_state, mcu_id)
                except AirrexError as err:
                    _LOGGER.debug("Statusabfrage fehlgeschlagen: %s", err)
        return dict(self.states)

    # ------------------------------------------------------------------
    # MQTT-Callbacks (kommen aus dem paho-Thread)
    # ------------------------------------------------------------------

    def _mqtt_message(self, mcu_id: str, kind: str, payload: dict[str, Any]) -> None:
        self.hass.loop.call_soon_threadsafe(self._handle_message, mcu_id, kind, payload)

    def _mqtt_connection(self, connected: bool) -> None:
        self.hass.loop.call_soon_threadsafe(self._handle_connection, connected)

    def _mqtt_auth_failed(self) -> None:
        self.hass.loop.call_soon_threadsafe(self._schedule_relogin)

    @callback
    def _handle_connection(self, connected: bool) -> None:
        self.mqtt_connected = connected
        self.async_update_listeners()
        if connected:
            for mcu_id in self.devices:
                self._schedule_state_request(mcu_id, 1.0)

    @callback
    def _schedule_relogin(self) -> None:
        self.hass.async_create_task(self._async_relogin())

    async def _async_relogin(self) -> None:
        if self._relogin_lock.locked():
            return
        async with self._relogin_lock:
            _LOGGER.info("MQTT-Anmeldung abgelehnt, melde neu an der Cloud an")
            try:
                await self.cloud.login()
            except AirrexAuthError:
                self.entry.async_start_reauth(self.hass)
                return
            except AirrexError as err:
                _LOGGER.warning("Neuanmeldung fehlgeschlagen: %s", err)
                return
            if self.mqtt is not None and self.cloud.mqtt_password:
                self.mqtt.set_password(self.cloud.mqtt_password)

    @callback
    def _handle_message(self, mcu_id: str, kind: str, payload: dict[str, Any]) -> None:
        if mcu_id not in self.devices:
            return
        if kind == "state":
            normalized = normalize_state(payload)
            current = self.states.get(mcu_id)
            raw = dict(current.raw) if current else {}
            raw.update(normalized)
            self.states[mcu_id] = HeaterState(raw=raw, timestamp=time.time())
            self.async_set_updated_data(dict(self.states))
        else:
            # Antwort auf einen Befehl: frischen Status holen
            self._schedule_state_request(mcu_id, 0.5)

    @callback
    def _schedule_state_request(self, mcu_id: str, delay: float) -> None:
        old = self._refresh_handles.pop(mcu_id, None)
        if old:
            old.cancel()

        @callback
        def _fire() -> None:
            self._refresh_handles.pop(mcu_id, None)
            self.hass.async_create_task(self._async_request_state(mcu_id))

        self._refresh_handles[mcu_id] = self.hass.loop.call_later(delay, _fire)

    async def _async_request_state(self, mcu_id: str) -> None:
        if self.mqtt is None or not self.mqtt.connected:
            return
        try:
            await self.hass.async_add_executor_job(self.mqtt.request_state, mcu_id)
        except AirrexError as err:
            _LOGGER.debug("Statusabfrage fehlgeschlagen: %s", err)

    # ------------------------------------------------------------------
    # Hilfen für Entitäten
    # ------------------------------------------------------------------

    def is_available(self, mcu_id: str) -> bool:
        state = self.states.get(mcu_id)
        return (
            self.mqtt_connected
            and state is not None
            and time.time() - state.timestamp < STALE_AFTER_S
        )

    async def async_send(self, mcu_id: str, command: str, value: str | int) -> None:
        if self.mqtt is None or not self.mqtt.connected:
            raise HomeAssistantError("Keine Verbindung zur Airrex-Cloud")
        try:
            await self.hass.async_add_executor_job(
                self.mqtt.send_command, mcu_id, command, value
            )
        except AirrexError as err:
            raise HomeAssistantError(str(err)) from err
        self._schedule_state_request(mcu_id, 1.5)

    async def async_set_power(self, mcu_id: str, on: bool) -> None:
        await self.async_send(mcu_id, CMD_POWER, 1 if on else 0)

    async def async_set_mode(self, mcu_id: str, mode: int) -> None:
        await self.async_send(mcu_id, CMD_MODE, mode)

    async def async_set_fan_level(self, mcu_id: str, level: int) -> None:
        await self.async_send(mcu_id, CMD_FAN_LEVEL, level)

    async def async_set_lock(self, mcu_id: str, locked: bool) -> None:
        await self.async_send(mcu_id, CMD_LOCK, 1 if locked else 0)

    async def async_set_off_timer(self, mcu_id: str, minutes: int) -> None:
        await self.async_send(mcu_id, CMD_OFF_TIMER, int(minutes))

    async def async_set_temperature(self, mcu_id: str, target: float) -> None:
        """Solltemperatur setzen. Das Gerät kennt nur hoch/runter, also in Schritten."""
        target_i = int(round(max(MIN_TEMP, min(MAX_TEMP, target))))
        lock = self._temp_locks.setdefault(mcu_id, asyncio.Lock())
        async with lock:
            state = self.states.get(mcu_id)
            if state is None or state.config_temp is None:
                raise HomeAssistantError("Aktuelle Solltemperatur unbekannt")
            if state.mode != MODE_THERMOSTAT:
                _LOGGER.info("Schalte in den Thermostat-Modus, um die Temperatur zu setzen")
                await self.async_set_mode(mcu_id, MODE_THERMOSTAT)
                await asyncio.sleep(1.5)
            diff = target_i - state.config_temp
            if diff == 0:
                return
            command = CMD_TEMP_UP if diff > 0 else CMD_TEMP_DOWN
            for _ in range(min(abs(diff), MAX_TEMP - MIN_TEMP)):
                await self.async_send(mcu_id, command, 1)
                await asyncio.sleep(STEP_DELAY_S)
            # Ziel schon mal vormerken, bis der echte Status kommt
            raw = dict(state.raw)
            raw[K_CONFIG_TEMP] = str(target_i)
            self.states[mcu_id] = HeaterState(raw=raw, timestamp=state.timestamp)
            self.async_set_updated_data(dict(self.states))
