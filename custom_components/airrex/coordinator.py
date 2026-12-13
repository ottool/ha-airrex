"""Coordinator: hält die Cloud-Verbindung und den Zustand aller Geräte."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

from homeassistant.components import persistent_notification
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
    DEFAULT_COMFORT_TEMP,
    DEFAULT_STANDBY_TEMP,
    DOMAIN,
    FUEL_RATES,
    OPT_ALLOW_REMOTE_OFF,
    OPT_RATE_HI,
    OPT_RATE_LO,
    POWER_HI,
    POWER_LO,
    K_CONFIG_TEMP,
    MAX_TEMP,
    MIN_TEMP,
    MODE_THERMOSTAT,
    POLL_INTERVAL_S,
    STALE_AFTER_S,
    SUPPORTED_MODEL_TYPES,
)

_LOGGER = logging.getLogger(__name__)

STEP_DELAY_S = 0.2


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
        self._msg_events: dict[str, asyncio.Event] = {}
        # Wohlfühl- und Bereitschaftstemperatur je Gerät (von Number-Entitäten gesetzt)
        self.comfort_temp: dict[str, float] = {}
        self.standby_temp: dict[str, float] = {}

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
            new_state = HeaterState(raw=raw, timestamp=time.time())
            if current is not None and current.power and new_state.power is False:
                self._notify_powered_off(mcu_id)
            if new_state.power:
                persistent_notification.async_dismiss(self.hass, self._notification_id(mcu_id))
            self.states[mcu_id] = new_state
            self.async_set_updated_data(dict(self.states))
        else:
            response = payload.get("response") or {}
            command = str(response.get("command", ""))
            value = response.get("value")
            current = self.states.get(mcu_id)
            # Bei Temperatur hoch/runter meldet das Gerät die neue Solltemperatur
            if (
                command in (CMD_TEMP_UP, CMD_TEMP_DOWN)
                and str(response.get("result")) == "1"
                and current is not None
                and current.mode == MODE_THERMOSTAT
                and value is not None
                and str(value).strip().isdigit()
            ):
                raw = dict(current.raw)
                raw[K_CONFIG_TEMP] = str(int(str(value).strip()))
                self.states[mcu_id] = HeaterState(raw=raw, timestamp=current.timestamp)
                self.async_set_updated_data(dict(self.states))
            # Antwort auf einen Befehl: frischen Status holen
            self._schedule_state_request(mcu_id, 0.5)
        event = self._msg_events.get(mcu_id)
        if event is not None:
            event.set()

    @staticmethod
    def _notification_id(mcu_id: str) -> str:
        return f"{DOMAIN}_{mcu_id}_off"

    @callback
    def _notify_powered_off(self, mcu_id: str) -> None:
        name = self.devices[mcu_id].name
        persistent_notification.async_create(
            self.hass,
            f"**{name}** ist ausgeschaltet. Die Heizung lässt sich aus der Ferne nicht wieder "
            "einschalten, nur am Gerät selbst.\n\n"
            "Tipp: Statt auszuschalten den Schalter *Heizen* auf Aus stellen. Dann bleibt die "
            "Heizung in Bereitschaft und lässt sich aus der Ferne wieder starten.",
            title="Airrex ausgeschaltet",
            notification_id=self._notification_id(mcu_id),
        )

    # ------------------------------------------------------------------
    # Optionen
    # ------------------------------------------------------------------

    @property
    def allow_remote_off(self) -> bool:
        return bool(self.entry.options.get(OPT_ALLOW_REMOTE_OFF, False))

    def fuel_rates(self, mcu_id: str) -> tuple[float, float]:
        dev = self.devices.get(mcu_id)
        default = FUEL_RATES.get(dev.model if dev else "", FUEL_RATES["AH-500i"])
        return (
            float(self.entry.options.get(OPT_RATE_LO, default[0])),
            float(self.entry.options.get(OPT_RATE_HI, default[1])),
        )

    def fuel_rate_now(self, mcu_id: str) -> float | None:
        """Aktueller Verbrauch in l/h, 0 ohne Flamme, None wenn unbekannt."""
        st = self.states.get(mcu_id)
        if st is None or st.power is None:
            return None
        if not st.power or not st.burning:
            return 0.0
        lo, hi = self.fuel_rates(mcu_id)
        if st.oil_pump == POWER_HI:
            return hi
        if st.oil_pump == POWER_LO:
            return lo
        return hi

    def get_comfort_temp(self, mcu_id: str) -> float:
        return self.comfort_temp.get(mcu_id, DEFAULT_COMFORT_TEMP)

    def get_standby_temp(self, mcu_id: str) -> float:
        return self.standby_temp.get(mcu_id, DEFAULT_STANDBY_TEMP)

    def is_heating_enabled(self, mcu_id: str) -> bool | None:
        """Heizen an = eingeschaltet und Solltemperatur über der Bereitschaftstemperatur."""
        st = self.states.get(mcu_id)
        if st is None or st.power is None:
            return None
        if not st.power or st.config_temp is None:
            return False
        if st.mode != MODE_THERMOSTAT:
            return True
        return st.config_temp > self.get_standby_temp(mcu_id)

    async def async_set_heating(self, mcu_id: str, enabled: bool) -> None:
        st = self.states.get(mcu_id)
        if st is None or not st.power:
            raise HomeAssistantError(
                "Die Heizung ist ausgeschaltet und lässt sich aus der Ferne nicht einschalten. "
                "Bitte am Gerät einschalten."
            )
        target = self.get_comfort_temp(mcu_id) if enabled else self.get_standby_temp(mcu_id)
        await self.async_set_temperature(mcu_id, target)

    async def _async_wait_for(
        self, mcu_id: str, predicate, timeout: float
    ) -> bool:
        """Warten, bis der Zustand eine Bedingung erfüllt."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            state = self.states.get(mcu_id)
            if state is not None and predicate(state):
                return True
            remaining = deadline - loop.time()
            if remaining <= 0:
                return False
            event = self._msg_events.setdefault(mcu_id, asyncio.Event())
            event.clear()
            try:
                await asyncio.wait_for(event.wait(), remaining)
            except TimeoutError:
                return False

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

    def _check_remote_off(self) -> None:
        if not self.allow_remote_off:
            raise HomeAssistantError(
                "Ausschalten aus der Ferne ist gesperrt: Die Heizung lässt sich danach nur am "
                "Gerät wieder einschalten. Nimm stattdessen den Schalter \"Heizen\" "
                "(Bereitschaft) oder erlaube das Ausschalten in den Optionen der Integration."
            )

    async def async_set_power(self, mcu_id: str, on: bool) -> None:
        st = self.states.get(mcu_id)
        if on:
            if st is not None and st.power:
                return
            raise HomeAssistantError(
                "Die Heizung lässt sich aus der Ferne nicht einschalten (Sperre in der "
                "Gerätefirmware). Bitte am Gerät einschalten."
            )
        self._check_remote_off()
        await self.async_send(mcu_id, CMD_POWER, 0)

    async def async_set_mode(self, mcu_id: str, mode: int) -> None:
        await self.async_send(mcu_id, CMD_MODE, mode)

    async def async_set_fan_level(self, mcu_id: str, level: int) -> None:
        await self.async_send(mcu_id, CMD_FAN_LEVEL, level)

    async def async_set_lock(self, mcu_id: str, locked: bool) -> None:
        await self.async_send(mcu_id, CMD_LOCK, 1 if locked else 0)

    async def async_set_off_timer(self, mcu_id: str, minutes: int) -> None:
        if minutes > 0:
            # Der Timer schaltet die Heizung ganz aus, also gilt die gleiche Sperre
            self._check_remote_off()
        await self.async_send(mcu_id, CMD_OFF_TIMER, int(minutes))

    async def async_set_temperature(self, mcu_id: str, target: float) -> None:
        """Solltemperatur setzen. Das Gerät kennt nur hoch/runter, also in Schritten.

        Gezählt wird mit den Antworten des Geräts, nicht vorab berechnet. So stimmt
        das Ergebnis auch, wenn mehrere Änderungen schnell hintereinander kommen.
        """
        target_i = int(round(max(MIN_TEMP, min(MAX_TEMP, target))))
        lock = self._temp_locks.setdefault(mcu_id, asyncio.Lock())
        async with lock:
            state = self.states.get(mcu_id)
            if state is None or state.config_temp is None:
                raise HomeAssistantError("Aktuelle Solltemperatur unbekannt")
            if state.mode != MODE_THERMOSTAT:
                _LOGGER.info("Schalte in den Thermostat-Modus, um die Temperatur zu setzen")
                await self.async_set_mode(mcu_id, MODE_THERMOSTAT)
                if not await self._async_wait_for(
                    mcu_id, lambda st: st.mode == MODE_THERMOSTAT, 8
                ):
                    raise HomeAssistantError("Gerät hat den Thermostat-Modus nicht bestätigt")
            for _ in range(MAX_TEMP - MIN_TEMP + 5):
                state = self.states[mcu_id]
                current = state.config_temp
                if current is None:
                    raise HomeAssistantError("Aktuelle Solltemperatur unbekannt")
                if current == target_i:
                    return
                command = CMD_TEMP_UP if target_i > current else CMD_TEMP_DOWN
                expected = current + (1 if command == CMD_TEMP_UP else -1)
                await self.async_send(mcu_id, command, 1)
                if not await self._async_wait_for(
                    mcu_id, lambda st, e=expected: st.config_temp == e, 4
                ):
                    raise HomeAssistantError(
                        "Gerät hat die Temperaturänderung nicht bestätigt"
                    )
                await asyncio.sleep(STEP_DELAY_S)
            _LOGGER.warning("Solltemperatur %s nicht erreicht", target_i)
