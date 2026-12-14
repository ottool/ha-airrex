"""Sensoren."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolume,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AirrexConfigEntry
from .api import HeaterState
from .const import ERROR_TEXTS
from .entity import AirrexEntity


@dataclass(frozen=True, kw_only=True)
class AirrexSensorDescription(SensorEntityDescription):
    value_fn: Callable[[HeaterState], Any]
    attrs_fn: Callable[[HeaterState], dict[str, Any]] | None = None


def _error_attrs(st: HeaterState) -> dict[str, Any]:
    return {"code": st.error_code}


SENSORS: tuple[AirrexSensorDescription, ...] = (
    AirrexSensorDescription(
        key="current_temperature",
        name="Raumtemperatur",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda st: st.current_temp,
    ),
    AirrexSensorDescription(
        key="target_temperature",
        name="Solltemperatur",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda st: st.config_temp,
    ),
    AirrexSensorDescription(
        key="fuel",
        name="Tankstand",
        icon="mdi:fuel",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda st: st.fuel_percent,
        attrs_fn=lambda st: {"stufe": st.fuel_level},
    ),
    AirrexSensorDescription(
        key="error",
        name="Fehler",
        icon="mdi:alert-circle-outline",
        device_class=SensorDeviceClass.ENUM,
        options=[*ERROR_TEXTS.values(), "Unbekannter Fehler"],
        value_fn=lambda st: (
            st.error_text if st.error_code in ERROR_TEXTS else
            (None if st.error_code is None else "Unbekannter Fehler")
        ),
        attrs_fn=_error_attrs,
    ),
    AirrexSensorDescription(
        key="oil_pump",
        name="Leistungsstufe",
        icon="mdi:fire",
        device_class=SensorDeviceClass.ENUM,
        options=["LO", "HI"],
        value_fn=lambda st: {1: "LO", 2: "HI"}.get(st.oil_pump)
        if st.oil_pump is not None
        else None,
        attrs_fn=lambda st: {
            "hinweis": "Im Thermostatbetrieb wählt das Gerät LO/HI selbst nach dem Abstand "
            "zwischen Raum- und Solltemperatur. Dieser Wert ist die Einstellung für den "
            "manuellen Betrieb."
        }
        if st.mode == 0
        else {},
    ),
    AirrexSensorDescription(
        key="input_voltage",
        name="Netzspannung",
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda st: st.input_voltage,
    ),
    AirrexSensorDescription(
        key="running_current",
        name="Stromaufnahme",
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda st: st.running_current,
    ),
    AirrexSensorDescription(
        key="rpm",
        name="Brennermotor Drehzahl",
        icon="mdi:fan",
        native_unit_of_measurement="rpm",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda st: st.rpm,
    ),
    AirrexSensorDescription(
        key="total_running",
        name="Gesamtlaufzeit",
        icon="mdi:counter",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda st: st.total_running,
    ),
    AirrexSensorDescription(
        key="wifi_rssi",
        name="WLAN-Signal",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda st: st.wifi_rssi,
    ),
    AirrexSensorDescription(
        key="mcu_version",
        name="Firmware Steuerung",
        icon="mdi:chip",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda st: st.mcu_version,
    ),
    AirrexSensorDescription(
        key="iot_version",
        name="Firmware WLAN-Modul",
        icon="mdi:chip",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda st: st.iot_version,
    ),
    AirrexSensorDescription(
        key="last_update",
        name="Letzte Meldung",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda st: datetime.fromtimestamp(st.timestamp, tz=timezone.utc)
        if st.timestamp
        else None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: AirrexConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        AirrexSensor(coordinator, dev, desc)
        for dev in coordinator.devices.values()
        for desc in SENSORS
    ]
    for dev in coordinator.devices.values():
        entities.append(AirrexFuelRateSensor(coordinator, dev))
        entities.append(AirrexFuelTotalSensor(coordinator, dev))
        entities.extend(AirrexBookSensor(coordinator, dev, desc) for desc in BOOK_SENSORS)
        entities.extend(AirrexBookSensor(coordinator, dev, desc) for desc in LEARN_SENSORS)
        entities.extend(AirrexBookSensor(coordinator, dev, desc) for desc in MODEL_SENSORS)
    async_add_entities(entities)


class AirrexSensor(AirrexEntity, SensorEntity):
    entity_description: AirrexSensorDescription

    def __init__(self, coordinator, device, description: AirrexSensorDescription) -> None:
        super().__init__(coordinator, device, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        st = self.state_obj
        return None if st is None else self.entity_description.value_fn(st)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        st = self.state_obj
        if st is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(st)


class AirrexFuelRateSensor(AirrexEntity, SensorEntity):
    """Geschätzter aktueller Dieselverbrauch nach Herstellerangabe (LO/HI)."""

    _attr_name = "Dieselverbrauch aktuell"
    _attr_icon = "mdi:gas-station"
    _attr_device_class = SensorDeviceClass.VOLUME_FLOW_RATE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfVolumeFlowRate.LITERS_PER_HOUR
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "fuel_rate")

    @property
    def native_value(self) -> float | None:
        return self.coordinator.fuel_rate_now(self.mcu_id)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        real = self.coordinator.fuel.get(self.mcu_id).real_rate
        return {"quelle": "gemessen (Tankbuch)" if real is not None else "Herstellerangabe"}


class AirrexFuelTotalSensor(AirrexEntity, RestoreSensor):
    """Geschätzter Gesamtverbrauch in Litern (läuft nur, solange die Flamme brennt)."""

    _attr_name = "Dieselverbrauch gesamt"
    _attr_icon = "mdi:gas-station"
    _attr_device_class = SensorDeviceClass.VOLUME
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS
    _attr_suggested_display_precision = 2

    # Längere Lücken (z.B. Internet weg) nicht hochrechnen
    MAX_GAP_S = 600

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "fuel_total")
        self._total = 0.0
        self._last_t: float | None = None
        self._last_rate: float | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        if last is not None and last.native_value is not None:
            try:
                self._total = float(last.native_value)
            except (TypeError, ValueError):
                self._total = 0.0
        self._sample()

    @property
    def available(self) -> bool:
        return True

    def _sample(self) -> None:
        now = time.monotonic()
        if self._last_t is not None and self._last_rate:
            dt = min(now - self._last_t, self.MAX_GAP_S)
            self._total += self._last_rate * dt / 3600
        rate = (
            self.coordinator.fuel_rate_now(self.mcu_id)
            if self.coordinator.is_available(self.mcu_id)
            else None
        )
        self._last_rate = rate
        self._last_t = now

    @callback
    def _handle_coordinator_update(self) -> None:
        self._sample()
        super()._handle_coordinator_update()

    @property
    def native_value(self) -> float:
        return round(self._total, 3)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        lo, hi = self.coordinator.fuel_rates(self.mcu_id)
        return {"verbrauch_lo_l_h": lo, "verbrauch_hi_l_h": hi}


# ----------------------------------------------------------------------
# Tankbuch
# ----------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class AirrexBookDescription(SensorEntityDescription):
    value_fn: Callable[[Any, str], Any]
    attrs_fn: Callable[[Any, str], dict[str, Any]] | None = None


def _range_hours(c, mcu_id: str) -> float | None:
    liters = c.tank_liters(mcu_id)
    real = c.fuel.get(mcu_id).real_rate
    rate = real if real is not None else c.fuel_rates(mcu_id)[1]
    if liters is None or not rate:
        return None
    return round(liters / rate, 1)


def _last_refuel(c, mcu_id: str) -> dict[str, Any]:
    book = c.fuel.get(mcu_id)
    if not book.refuels:
        return {"tankvorgaenge": 0}
    last = book.refuels[-1]
    return {
        "tankvorgaenge": len(book.refuels),
        "zuletzt": datetime.fromtimestamp(last["time"], timezone.utc).isoformat(),
        "zuletzt_liter": last["liters"],
        "zuletzt_voll": last.get("full", False),
    }


BOOK_SENSORS: tuple[AirrexBookDescription, ...] = (
    AirrexBookDescription(
        key="tank_liters",
        name="Diesel im Tank",
        icon="mdi:barrel",
        device_class=SensorDeviceClass.VOLUME_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=1,
        value_fn=lambda c, m: None
        if (v := c.tank_liters(m)) is None
        else round(v, 2),
        attrs_fn=lambda c, m: {
            "tankgroesse_l": c.tank_capacity(m),
            "quelle": "Tankbuch"
            if c.fuel.get(m).tank_liters is not None
            else "Tankanzeige (20-%-Schritte)",
        },
    ),
    AirrexBookDescription(
        key="range_hours",
        name="Reichweite",
        icon="mdi:timer-sand",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        value_fn=_range_hours,
    ),
    AirrexBookDescription(
        key="burn_hours",
        name="Brennstunden",
        icon="mdi:fire-circle",
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        value_fn=lambda c, m: round(c.fuel.get(m).burn_hours, 3),
    ),
    AirrexBookDescription(
        key="refueled_total",
        name="Getankt gesamt",
        icon="mdi:gas-station-outline",
        device_class=SensorDeviceClass.VOLUME,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=1,
        value_fn=lambda c, m: round(c.fuel.get(m).refueled_total, 2),
        attrs_fn=_last_refuel,
    ),
    AirrexBookDescription(
        key="fuel_cost_total",
        name="Dieselkosten gesamt",
        icon="mdi:cash",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
        value_fn=lambda c, m: None
        if (v := c.fuel.get(m).cost_total) is None
        else round(v, 2),
        attrs_fn=lambda c, m: {"letzter_preis_pro_liter": c.fuel.get(m).last_price},
    ),
    AirrexBookDescription(
        key="fuel_rate_real",
        name="Verbrauch gemessen",
        icon="mdi:chart-line",
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfVolumeFlowRate.LITERS_PER_HOUR,
        suggested_display_precision=2,
        value_fn=lambda c, m: None
        if (v := c.fuel.get(m).real_rate) is None
        else round(v, 3),
        attrs_fn=lambda c, m: {
            "brennstunden_messung": round(c.fuel.get(m).measured_hours, 2),
            "liter_messung": round(c.fuel.get(m).measured_liters, 2),
            "herstellerangabe_lo_hi": list(c.fuel_rates(m)),
        },
    ),
)


LEARN_SENSORS: tuple[AirrexBookDescription, ...] = (
    AirrexBookDescription(
        key="diesel_price",
        name="Dieselpreis",
        icon="mdi:currency-eur",
        native_unit_of_measurement="EUR/L",
        suggested_display_precision=3,
        value_fn=lambda c, m: c.current_price(m),
        attrs_fn=lambda c, m: {
            "gesetzt": None
            if c.fuel.get(m).current_price_time is None
            else datetime.fromtimestamp(c.fuel.get(m).current_price_time, timezone.utc).isoformat()
        },
    ),
    AirrexBookDescription(
        key="learn_overshoot",
        name="Gelernt Überschwingen",
        icon="mdi:chart-bell-curve",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTemperature.KELVIN,
        suggested_display_precision=2,
        value_fn=lambda c, m: c.learner.get(m).overshoot,
        attrs_fn=lambda c, m: {
            "schaltet_aus_vor_ziel_k": c.learner.get(m).stop_offset,
            "zyklen": c.learner.get(m).cycles,
        },
    ),
    AirrexBookDescription(
        key="learn_undershoot",
        name="Gelernt Nachlauf beim Start",
        icon="mdi:chart-bell-curve-cumulative",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfTemperature.KELVIN,
        suggested_display_precision=2,
        value_fn=lambda c, m: c.learner.get(m).undershoot,
        attrs_fn=lambda c, m: {"schaltet_frueher_ein_k": c.learner.get(m).start_offset},
    ),
    AirrexBookDescription(
        key="learn_rate",
        name="Aufheizrate",
        icon="mdi:thermometer-chevron-up",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement="K/h",
        suggested_display_precision=1,
        value_fn=lambda c, m: c.learner.get(m).rate_kph,
    ),
    AirrexBookDescription(
        key="learn_cycles",
        name="Takte pro Stunde",
        icon="mdi:sine-wave",
        entity_category=EntityCategory.DIAGNOSTIC,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c, m: c.learner.get(m).cycles_per_hour(),
    ),
)


def _ts(value):
    return None if value is None else datetime.fromtimestamp(value, timezone.utc)


MODEL_SENSORS: tuple[AirrexBookDescription, ...] = (
    AirrexBookDescription(
        key="stage_live",
        name="Stufe läuft",
        icon="mdi:fan-speed-1",
        device_class=SensorDeviceClass.ENUM,
        options=["LO", "HI", "aus"],
        value_fn=lambda c, m: "aus"
        if not (c.states.get(m) and c.states[m].power and c.states[m].burning)
        else {1: "LO", 2: "HI"}.get(c.live_stage(m)),
        attrs_fn=lambda c, m: {
            "drehzahl": c.states[m].rpm if c.states.get(m) else None,
            "hinweis": "Erkannt an der Brennerdrehzahl (unter 3450 U/min = LO).",
        },
    ),
    AirrexBookDescription(
        key="preheat_minutes",
        name="Vorheizzeit",
        icon="mdi:timer-play-outline",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        value_fn=lambda c, m: None
        if (h := c.preheat_hours_now(m)) is None
        else round(h * 60),
        attrs_fn=lambda c, m: {
            "raum": c.room_temperature(m),
            "aussen": c.outdoor_temperature(),
            "ziel": c.get_comfort_temp(m),
            "erreichbar": c.preheat_hours_now(m) is not None,
        },
    ),
    AirrexBookDescription(
        key="preheat_start",
        name="Vorheizen startet",
        icon="mdi:clock-start",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda c, m: _ts(c.preheat_start(m)),
    ),
    AirrexBookDescription(
        key="insulation_tau",
        name="Auskühlzeit",
        icon="mdi:home-thermometer-outline",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        value_fn=lambda c, m: None
        if not (k := c.learner.get(m).k_per_h)
        else round(1 / k, 1),
        attrs_fn=lambda c, m: {
            "erklaerung": "Je länger, desto besser hält die Halle die Wärme. "
            "Nach dieser Zeit ist ohne Heizen gut 60 % des Abstands zur Außentemperatur weg.",
            "waermeverlust_k_pro_h_je_k": c.learner.get(m).k_per_h,
            "messungen": c.learner.get(m).k_samples,
        },
    ),
    AirrexBookDescription(
        key="heating_power",
        name="Heizleistung",
        icon="mdi:thermometer-chevron-up",
        native_unit_of_measurement="K/h",
        suggested_display_precision=1,
        value_fn=lambda c, m: c.learner.get(m).p_kph,
        attrs_fn=lambda c, m: {
            "erklaerung": "So schnell würde die Heizung die Halle ohne Wärmeverlust aufheizen.",
            "messungen": c.learner.get(m).p_samples,
        },
    ),
)


class AirrexBookSensor(AirrexEntity, SensorEntity):
    """Werte aus dem Tankbuch. Bleiben auch ohne Verbindung verfügbar."""

    entity_description: AirrexBookDescription

    def __init__(self, coordinator, device, description: AirrexBookDescription) -> None:
        super().__init__(coordinator, device, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator, self.mcu_id)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator, self.mcu_id)
