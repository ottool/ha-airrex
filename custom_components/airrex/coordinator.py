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
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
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
from .fuel import FuelBook
from .learning import Learner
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
    DEFAULT_EXT_HYSTERESIS,
    DEFAULT_STANDBY_TEMP,
    DOMAIN,
    EXT_BOOST_OFFSET,
    EXT_ECO_OFFSET,
    EXT_MIN_INTERVAL_S,
    DEFAULT_CO_THRESHOLD,
    DEFAULT_MIN_OFF,
    DEFAULT_MIN_ON,
    OPT_CO_SENSOR,
    OPT_CO_THRESHOLD,
    OPT_EXT_HYSTERESIS,
    OPT_EXT_SENSOR,
    OPT_LEARNING,
    OPT_MIN_OFF,
    OPT_MIN_ON,
    OPT_PRICE_SENSOR,
    OPT_CONTROL,
    OPT_BOOST_K,
    DEFAULT_BOOST_K,
    OPT_HOLD_ABOVE,
    DEFAULT_HOLD_ABOVE,
    LO_AFTER_IGNITION_S,
    CONTROL_MANUAL_LO,
    RPM_LO_HI_LIMIT,
    MODE_MANUAL,
    CMD_TEMP_DOWN as _CMD_DOWN,
    CMD_TEMP_UP as _CMD_UP,
    DEFAULT_OUTDOOR,
    OPT_OUTDOOR,
    PREHEAT_EXTRA_MIN,
    PREHEAT_SAFETY,
    OPT_TANK_CAPACITY,
    TANK_CAPACITY,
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
STAGE_KEY_GAP_S = 2
STAGE_FIX_INTERVAL_S = 120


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
        # Regelung (Sparbetrieb / externer Thermostat)
        self.eco: dict[str, bool] = {}
        self.heating_on: dict[str, bool] = {}
        self._demand: dict[str, bool] = {}
        self._last_regulation: dict[str, float] = {}
        self.fuel = FuelBook(hass, entry.entry_id)
        self.unsub_external = lambda: None
        self.unsub_co = lambda: None
        # Vorheizen: Ziel-Zeitpunkt (Unix-Zeit) je Gerät
        self.preheat_until: dict[str, float] = {}
        self._preheat_started: dict[str, bool] = {}
        self._preheat_warned: dict[str, bool] = {}
        self._last_stage_fix: dict[str, float] = {}
        self._flame_since: dict[str, float] = {}
        # Aufheizphase (HI bis zum Ziel) je Gerät
        self._heating_up: dict[str, bool] = {}
        self.learner = Learner(hass, entry.entry_id)

    # ------------------------------------------------------------------
    # Start / Stopp
    # ------------------------------------------------------------------

    async def async_setup(self) -> None:
        await self.fuel.async_load()
        await self.learner.async_load()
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
        await self.fuel.async_save()
        await self.learner.async_save()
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
            old = self.states.get(mcu_id)
            if new_state.burning and not (old and old.burning):
                self._flame_since[mcu_id] = time.monotonic()
            self.states[mcu_id] = new_state
            self.fuel.sample(
                mcu_id, bool(new_state.power and new_state.burning), self.fuel_rate_now(mcu_id) or 0.0
            )
            self.async_set_updated_data(dict(self.states))
            self.learner.observe_thermal(
                mcu_id,
                bool(new_state.power and new_state.burning),
                self.room_temperature(mcu_id),
                self.outdoor_temperature(),
            )
            if self.is_regulated(mcu_id):
                self.hass.async_create_task(self.async_regulate(mcu_id))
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
        real = self.fuel.get(mcu_id).real_rate
        if real is not None:
            return round(real, 3)
        lo, hi = self.fuel_rates(mcu_id)
        if self.live_stage(mcu_id) == POWER_HI:
            return hi
        if self.live_stage(mcu_id) == POWER_LO:
            return lo
        return hi

    def tank_capacity(self, mcu_id: str) -> float:
        dev = self.devices.get(mcu_id)
        default = TANK_CAPACITY.get(dev.model if dev else "", TANK_CAPACITY["AH-500i"])
        return float(self.entry.options.get(OPT_TANK_CAPACITY, default))

    def tank_estimate_from_level(self, mcu_id: str) -> float | None:
        """Tankinhalt grob aus der Tankanzeige (20-%-Schritte)."""
        st = self.states.get(mcu_id)
        if st is None or st.fuel_percent is None:
            return None
        return self.tank_capacity(mcu_id) * st.fuel_percent / 100

    def tank_liters(self, mcu_id: str) -> float | None:
        liters = self.fuel.get(mcu_id).tank_liters
        return liters if liters is not None else self.tank_estimate_from_level(mcu_id)

    def async_refuel(
        self, mcu_id: str, liters: float, price: float | None = None, full: bool = False
    ) -> None:
        capacity = self.tank_capacity(mcu_id)
        if price is None:
            price = self.price_from_sensor()
        if price is None:
            price = self.fuel.get(mcu_id).current_price
        if full and liters <= 0:
            # Nur "Tank ist voll" melden, ohne Menge
            self.fuel.set_tank(mcu_id, capacity)
        else:
            self.fuel.refuel(
                mcu_id,
                liters,
                capacity,
                price=price,
                full=full,
                tank_estimate=self.tank_estimate_from_level(mcu_id),
            )
        self.async_update_listeners()

    def price_from_sensor(self) -> float | None:
        entity_id = self.entry.options.get(OPT_PRICE_SENSOR)
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        try:
            return round(float(state.state), 3) if state else None
        except ValueError:
            return None

    def current_price(self, mcu_id: str) -> float | None:
        price = self.price_from_sensor()
        return price if price is not None else self.fuel.get(mcu_id).current_price

    # ------------------------------------------------------------------
    # Außentemperatur, Hallenmodell und Vorheizen
    # ------------------------------------------------------------------

    @property
    def outdoor_source(self) -> str | None:
        src = self.entry.options.get(OPT_OUTDOOR)
        if src:
            return src
        if self.hass.states.get(DEFAULT_OUTDOOR):
            return DEFAULT_OUTDOOR
        # sonst die erste Wetter-Entität, z. B. weather.home
        weather = sorted(self.hass.states.async_entity_ids("weather"))
        return weather[0] if weather else None

    def outdoor_temperature(self) -> float | None:
        src = self.outdoor_source
        if not src:
            return None
        state = self.hass.states.get(src)
        if state is None:
            return None
        if src.startswith("weather."):
            value = state.attributes.get("temperature")
        else:
            value = state.state
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def room_temperature(self, mcu_id: str) -> float | None:
        ext = self.external_temperature()
        if ext is not None:
            return ext
        st = self.states.get(mcu_id)
        return None if st is None else st.current_temp

    def preheat_hours_now(self, mcu_id: str) -> float | None:
        """Vorheizzeit bis zur Wohlfühltemperatur unter jetzigen Bedingungen."""
        t_in = self.room_temperature(mcu_id)
        t_out = self.outdoor_temperature()
        if t_in is None:
            return None
        if t_out is None:
            t_out = t_in
        return self.learner.preheat_hours(mcu_id, t_in, t_out, self.get_comfort_temp(mcu_id))

    def preheat_start(self, mcu_id: str) -> float | None:
        """Unix-Zeit, zu der für den geplanten Zeitpunkt gestartet wird."""
        until = self.preheat_until.get(mcu_id)
        if until is None:
            return None
        hours = self.preheat_hours_now(mcu_id)
        if hours is None:
            return time.time()  # nicht erreichbar: sofort starten
        return until - hours * 3600 * PREHEAT_SAFETY - PREHEAT_EXTRA_MIN * 60

    def set_preheat(self, mcu_id: str, until: float | None, temperature: float | None = None) -> None:
        if temperature is not None:
            self.comfort_temp[mcu_id] = float(temperature)
        if until is None:
            self.preheat_until.pop(mcu_id, None)
        else:
            self.preheat_until[mcu_id] = until
        self._preheat_started[mcu_id] = False
        self._preheat_warned[mcu_id] = False
        self.async_update_listeners()
        self.hass.async_create_task(self.async_check_preheat())

    async def async_check_preheat(self, _now=None) -> None:
        now = time.time()
        for mcu_id, until in list(self.preheat_until.items()):
            if now > until + 3 * 3600:
                self.preheat_until.pop(mcu_id, None)
                self.async_update_listeners()
                continue
            if self._preheat_started.get(mcu_id):
                continue
            start = self.preheat_start(mcu_id)
            if start is None or now < start:
                continue
            st = self.states.get(mcu_id)
            if st is None or not st.power:
                if not self._preheat_warned.get(mcu_id):
                    self._preheat_warned[mcu_id] = True
                    persistent_notification.async_create(
                        self.hass,
                        f"Vorheizen von **{self.devices[mcu_id].name}** sollte jetzt starten, "
                        "aber die Heizung ist ausgeschaltet. Fernstart geht nur in Bereitschaft.",
                        title="Airrex: Vorheizen nicht möglich",
                        notification_id=f"{DOMAIN}_{mcu_id}_preheat",
                    )
                continue
            self._preheat_started[mcu_id] = True
            _LOGGER.info("Vorheizen %s startet", mcu_id)
            try:
                await self.async_set_heating(mcu_id, True)
            except HomeAssistantError as err:
                _LOGGER.warning("Vorheizen fehlgeschlagen: %s", err)
            self.async_update_listeners()

    @callback
    def async_start_preheat_timer(self):
        return async_track_time_interval(self.hass, self.async_check_preheat, timedelta(minutes=1))

    # ------------------------------------------------------------------
    # CO-Abschaltung
    # ------------------------------------------------------------------

    @property
    def co_sensor(self) -> str | None:
        return self.entry.options.get(OPT_CO_SENSOR) or None

    def co_alarm_now(self) -> bool:
        """Meldet der CO-Melder gerade Alarm?"""
        entity_id = self.co_sensor
        if not entity_id:
            return False
        state = self.hass.states.get(entity_id)
        if state is None:
            return False
        if entity_id.startswith("binary_sensor."):
            return state.state == "on"
        try:
            ppm = float(state.state)
        except ValueError:
            return False
        return ppm >= float(self.entry.options.get(OPT_CO_THRESHOLD, DEFAULT_CO_THRESHOLD))

    async def async_co_shutdown(self, mcu_id: str, reason: str) -> None:
        """Heizung wegen CO sofort ausschalten. Gilt auch, wenn Ausschalten gesperrt ist."""
        name = self.devices[mcu_id].name
        self.heating_on[mcu_id] = False
        persistent_notification.async_create(
            self.hass,
            f"**CO-Alarm:** {reason}. **{name}** wird ausgeschaltet. Halle sofort lüften und "
            "verlassen. Bei Beschwerden 112 rufen. Die Heizung lässt sich erst wieder am "
            "Gerät einschalten.",
            title="Airrex: CO-Alarm",
            notification_id=f"{DOMAIN}_{mcu_id}_co",
        )
        self.hass.bus.async_fire(f"{DOMAIN}_co_alarm", {"device": name, "mcu_id": mcu_id, "reason": reason})
        _LOGGER.warning("CO-Alarm (%s): schalte %s aus", reason, name)
        st = self.states.get(mcu_id)
        if st is not None and st.power is False:
            return
        for attempt in range(5):
            try:
                await self.async_send(mcu_id, CMD_POWER, 0)
            except HomeAssistantError as err:
                _LOGGER.error("CO-Abschaltung Versuch %s fehlgeschlagen: %s", attempt + 1, err)
            if await self._async_wait_for(mcu_id, lambda st: st.power is False, 10):
                return
        _LOGGER.error("CO-Abschaltung von %s nicht bestätigt", name)

    @callback
    def async_track_co(self):
        if not self.co_sensor:
            return lambda: None

        @callback
        def _changed(event: Event) -> None:
            self.async_update_listeners()
            if self.co_alarm_now():
                state = event.data.get("new_state")
                reason = f"{self.co_sensor} = {state.state if state else '?'}"
                for mcu_id in self.devices:
                    self.hass.async_create_task(self.async_co_shutdown(mcu_id, reason))

        return async_track_state_change_event(self.hass, [self.co_sensor], _changed)

    def note_target_change(self, mcu_id: str, old: float, new: float) -> None:
        """Wohlfühltemperatur von Hand geändert: sofort darauf reagieren.

        Wer das Ziel anhebt, will Wärme jetzt und nicht erst nach der Mindestpause.
        Wer es senkt, will nicht, dass sie noch die Mindestlaufzeit durchheizt.
        """
        if new != old:
            self.learner.release_min_times(mcu_id)

    def get_comfort_temp(self, mcu_id: str) -> float:
        return self.comfort_temp.get(mcu_id, DEFAULT_COMFORT_TEMP)

    def get_standby_temp(self, mcu_id: str) -> float:
        return self.standby_temp.get(mcu_id, DEFAULT_STANDBY_TEMP)

    def is_heating_enabled(self, mcu_id: str) -> bool | None:
        """Heizen an = eingeschaltet und Solltemperatur über der Bereitschaftstemperatur."""
        st = self.states.get(mcu_id)
        if st is None or st.power is None:
            return None
        if self.is_regulated(mcu_id):
            return bool(st.power) and self.heating_on.get(mcu_id, False)
        if not st.power or st.config_temp is None:
            return False
        if st.mode != MODE_THERMOSTAT:
            return True
        return st.config_temp > self.get_standby_temp(mcu_id)

    async def async_set_heating(self, mcu_id: str, enabled: bool) -> None:
        if enabled and self.co_alarm_now():
            raise HomeAssistantError("CO-Alarm aktiv: Heizen ist gesperrt, bis der Melder entwarnt.")
        st = self.states.get(mcu_id)
        if st is None or not st.power:
            raise HomeAssistantError(
                "Die Heizung ist ausgeschaltet und lässt sich aus der Ferne nicht einschalten. "
                "Bitte am Gerät einschalten."
            )
        if self.is_regulated(mcu_id):
            self.heating_on[mcu_id] = enabled
            self.async_update_listeners()
            await self.async_regulate(mcu_id, force=True, raise_errors=True)
            return
        target = self.get_comfort_temp(mcu_id) if enabled else self.get_standby_temp(mcu_id)
        await self.async_set_temperature(mcu_id, target)

    # ------------------------------------------------------------------
    # Regelung: Sparbetrieb und externer Thermostat
    # ------------------------------------------------------------------

    @property
    def external_sensor(self) -> str | None:
        return self.entry.options.get(OPT_EXT_SENSOR) or None

    @property
    def external_hysteresis(self) -> float:
        return float(self.entry.options.get(OPT_EXT_HYSTERESIS, DEFAULT_EXT_HYSTERESIS))

    def external_temperature(self) -> float | None:
        entity_id = self.external_sensor
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, ""):
            return None
        try:
            value = float(state.state)
        except ValueError:
            value = state.attributes.get("current_temperature")
            if value is None:
                return None
            value = float(value)
        return value

    def is_regulated(self, mcu_id: str) -> bool:
        """Wird die Solltemperatur des Geräts von Home Assistant nachgeführt?"""
        return (
            bool(self.external_sensor)
            or self.eco.get(mcu_id, False)
            or self.manual_lo_control
        )

    @property
    def manual_lo_control(self) -> bool:
        return self.entry.options.get(OPT_CONTROL) == CONTROL_MANUAL_LO

    def live_stage(self, mcu_id: str) -> int | None:
        """Stufe, die gerade wirklich läuft: 1 = LO, 2 = HI.

        Im Thermostatbetrieb meldet das Gerät nur die Einstellung, deshalb bei
        brennender Flamme an der Brennerdrehzahl erkennen.
        """
        st = self.states.get(mcu_id)
        if st is None:
            return None
        if st.power and st.burning and st.rpm:
            return 1 if st.rpm < RPM_LO_HI_LIMIT else 2
        return st.oil_pump

    def target_for_climate(self, mcu_id: str) -> float | None:
        """Solltemperatur, die das Klima-Element zeigt."""
        if self.is_regulated(mcu_id):
            if self.heating_on.get(mcu_id, False):
                return self.get_comfort_temp(mcu_id)
            return self.get_standby_temp(mcu_id)
        st = self.states.get(mcu_id)
        return None if st is None else st.config_temp

    def desired_device_temp(self, mcu_id: str) -> int | None:
        """Solltemperatur, die das Gerät gerade bekommen soll."""
        st = self.states.get(mcu_id)
        if st is None or not st.power:
            return None
        standby = int(round(self.get_standby_temp(mcu_id)))
        comfort = self.get_comfort_temp(mcu_id)
        eco = self.eco.get(mcu_id, False)
        room = st.current_temp
        if not self.heating_on.get(mcu_id, False) or self.co_alarm_now():
            self._demand[mcu_id] = False
            desired = standby
        elif self.external_sensor:
            ext = self.external_temperature()
            if ext is None:
                # Sensor weg: Gerät regelt selbst auf die Wohlfühltemperatur
                desired = int(round(comfort))
            else:
                before = self._demand.get(mcu_id, False)
                opts = self.entry.options
                demand = self.learner.decide(
                    mcu_id,
                    before,
                    ext,
                    comfort,
                    self.external_hysteresis,
                    learning=bool(opts.get(OPT_LEARNING, True)),
                    min_on_s=float(opts.get(OPT_MIN_ON, DEFAULT_MIN_ON)) * 60,
                    min_off_s=float(opts.get(OPT_MIN_OFF, DEFAULT_MIN_OFF)) * 60,
                )
                if before and not demand:
                    self.learner.note_heating_rate(mcu_id, ext)
                self.learner.observe(mcu_id, demand, ext)
                self._demand[mcu_id] = demand
                if not demand:
                    desired = standby
                elif room is None:
                    desired = int(round(comfort))
                else:
                    desired = int(room) + (EXT_ECO_OFFSET if eco else EXT_BOOST_OFFSET)
        elif room is None:
            desired = int(round(comfort))
        else:
            # Sparbetrieb mit Gerätefühler: Ziel nur knapp über dem Raum, dann
            # wählt das Gerät LO. Schrittweise bis zur Wohlfühltemperatur.
            desired = min(int(round(comfort)), int(room) + EXT_ECO_OFFSET)
        return max(MIN_TEMP, min(MAX_TEMP, desired))

    async def async_regulate(
        self, mcu_id: str, force: bool = False, raise_errors: bool = False
    ) -> None:
        if not self.is_regulated(mcu_id):
            return
        if self.manual_lo_control:
            await self._async_regulate_manual(mcu_id, force, raise_errors)
            return
        st = self.states.get(mcu_id)
        if st is None or not st.power or st.mode != MODE_THERMOSTAT or st.config_temp is None:
            return
        lock = self._temp_locks.setdefault(mcu_id, asyncio.Lock())
        if lock.locked() and not force:
            return
        before = self._demand.get(mcu_id)
        desired = self.desired_device_temp(mcu_id)
        if desired is None or desired == st.config_temp:
            return
        now = time.monotonic()
        changed_demand = before != self._demand.get(mcu_id)
        if (
            not force
            and not changed_demand
            and now - self._last_regulation.get(mcu_id, 0.0) < EXT_MIN_INTERVAL_S
        ):
            return
        self._last_regulation[mcu_id] = now
        _LOGGER.debug("Regelung %s: Gerätesoll %s -> %s", mcu_id, st.config_temp, desired)
        try:
            await self.async_set_temperature(mcu_id, desired)
        except HomeAssistantError as err:
            if raise_errors:
                raise
            _LOGGER.warning("Regelung: Solltemperatur setzen fehlgeschlagen: %s", err)

    def boost_wanted(self, mcu_id: str) -> bool:
        """HI während der Aufheizphase. Mit Sparbetrieb (Leise) nie."""
        if self.eco.get(mcu_id, False):
            return False
        return self._heating_up.get(mcu_id, False)

    def manual_demand(self, mcu_id: str) -> bool:
        """Wärmebedarf und Aufheizphase für die Regelart „Manuell LO“.

        Aufheizen auf HI bis zur Wohlfühltemperatur, dann auf LO weiterlaufen bis
        Ziel + Puffer, dann aus. Hält LO die Temperatur nicht, wieder HI.
        """
        if not self.heating_on.get(mcu_id, False) or self.co_alarm_now():
            self._demand[mcu_id] = False
            self._heating_up[mcu_id] = False
            return False
        temp = self.room_temperature(mcu_id)
        if temp is None:
            return self._demand.get(mcu_id, False)
        before = self._demand.get(mcu_id, False)
        opts = self.entry.options
        target = self.get_comfort_temp(mcu_id)
        hyst = self.external_hysteresis
        boost = float(opts.get(OPT_BOOST_K, DEFAULT_BOOST_K))
        demand = self.learner.decide(
            mcu_id,
            before,
            temp,
            target,
            hyst,
            learning=bool(opts.get(OPT_LEARNING, True)),
            min_on_s=float(opts.get(OPT_MIN_ON, DEFAULT_MIN_ON)) * 60,
            min_off_s=float(opts.get(OPT_MIN_OFF, DEFAULT_MIN_OFF)) * 60,
            hold=float(opts.get(OPT_HOLD_ABOVE, DEFAULT_HOLD_ABOVE)),
        )
        if before and not demand:
            self.learner.note_heating_rate(mcu_id, temp)
        self.learner.observe(mcu_id, demand, temp)
        self._demand[mcu_id] = demand
        # Aufheizphase führen
        if not demand:
            self._heating_up[mcu_id] = False
        elif temp >= target:
            self._heating_up[mcu_id] = False  # Ziel erreicht: halten auf LO
        elif not before and target - temp > boost:
            self._heating_up[mcu_id] = True  # kalter Start
        elif before and target - temp > max(boost, hyst):
            self._heating_up[mcu_id] = True  # LO hält nicht, wieder HI
        return demand

    async def _async_regulate_manual(
        self, mcu_id: str, force: bool, raise_errors: bool
    ) -> None:
        st = self.states.get(mcu_id)
        if st is None or not st.power:
            return
        lock = self._temp_locks.setdefault(mcu_id, asyncio.Lock())
        if lock.locked():
            return
        demand = self.manual_demand(mcu_id)
        standby = int(round(self.get_standby_temp(mcu_id)))
        try:
            if demand:
                if st.mode != MODE_MANUAL:
                    _LOGGER.debug("Regelung %s: Wärmebedarf, manuell auf LO", mcu_id)
                    await self.async_set_mode(mcu_id, MODE_MANUAL)
                    if not await self._async_wait_for(
                        mcu_id, lambda s: s.mode == MODE_MANUAL, 10
                    ):
                        raise HomeAssistantError("Gerät hat den manuellen Betrieb nicht bestätigt")
                cur = self.states[mcu_id]
                high = self.boost_wanted(mcu_id)
                if high:
                    if cur.oil_pump != 2:
                        await self.async_set_stage(mcu_id, True)
                else:
                    needs_fix = cur.oil_pump == 1 and self.live_stage(mcu_id) == 2
                    if cur.oil_pump != 1 or needs_fix:
                        await self.async_set_stage(mcu_id, False)
            elif st.mode != MODE_THERMOSTAT or st.config_temp != standby:
                _LOGGER.debug("Regelung %s: kein Bedarf, Thermostat auf %s °C", mcu_id, standby)
                await self.async_set_temperature(mcu_id, standby)
        except HomeAssistantError as err:
            if raise_errors:
                raise
            _LOGGER.warning("Regelung (manuell LO) fehlgeschlagen: %s", err)

    @callback
    def async_track_external(self):
        """Auf Änderungen des externen Fühlers reagieren. Gibt die Abmeldung zurück."""
        if not self.external_sensor:
            return lambda: None

        @callback
        def _changed(event: Event) -> None:
            self.async_update_listeners()
            for mcu_id in self.devices:
                st = self.states.get(mcu_id)
                if st is not None:
                    self.learner.observe_thermal(
                        mcu_id,
                        bool(st.power and st.burning),
                        self.room_temperature(mcu_id),
                        self.outdoor_temperature(),
                    )
                self.hass.async_create_task(self.async_regulate(mcu_id))

        return async_track_state_change_event(self.hass, [self.external_sensor], _changed)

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

    async def async_set_stage(self, mcu_id: str, high: bool) -> None:
        """LO/HI im manuellen Betrieb setzen.

        Am Gerät wählen die Pfeiltasten im manuellen Betrieb die Stufe. Erst die
        Pfeiltaste versuchen, dann den älteren Befehl, jeweils mit Bestätigung.
        """
        want = 2 if high else 1
        st = self.states.get(mcu_id)
        if st is None:
            raise HomeAssistantError("Gerätezustand unbekannt")
        if st.oil_pump == want:
            if high or self.live_stage(mcu_id) != 2 or st.mode != MODE_MANUAL:
                return
            # Firmware 16: Nach dem Zünden läuft sie trotz Einstellung LO auf HI.
            # Einmal HI und wieder LO drücken, dann übernimmt sie LO wirklich.
            now = time.monotonic()
            if now - self._last_stage_fix.get(mcu_id, 0.0) < STAGE_FIX_INTERVAL_S:
                return
            if now - self._flame_since.get(mcu_id, 0.0) < LO_AFTER_IGNITION_S:
                return  # Anlaufphase: LO wird ignoriert, Tastendrücke würden nur piepen
            # Vor dem Drücken merken, damit parallele Aufrufe nicht doppelt drücken
            self._last_stage_fix[mcu_id] = now
            _LOGGER.debug("Stufe %s: Einstellung LO, läuft aber HI, Taste neu drücken", mcu_id)
            await self.async_send(mcu_id, _CMD_UP, 1)
            await self._async_wait_for(mcu_id, lambda s: s.oil_pump == 2, 8)
            # Kurze Pause zwischen den Tastendrücken. Direkt nach dem Zünden ignoriert das
            # Gerät LO für etwa 2 bis 3 Minuten, dann greift der nächste Versuch.
            await asyncio.sleep(STAGE_KEY_GAP_S)
            await self.async_send(mcu_id, _CMD_DOWN, 1)
            await self._async_wait_for(mcu_id, lambda s: s.oil_pump == 1, 8)
            return
        attempts = [(CMD_FAN_LEVEL, 1 if high else 0)]
        if st.mode == MODE_MANUAL:
            attempts.insert(0, (_CMD_UP if high else _CMD_DOWN, 1))
        for cmd, value in attempts:
            await self.async_send(mcu_id, cmd, value)
            if await self._async_wait_for(mcu_id, lambda s: s.oil_pump == want, 8):
                return
        raise HomeAssistantError("Gerät hat die Stufe nicht übernommen")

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
