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
