"""Sensoren."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from homeassistant.components.sensor import (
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
)
from homeassistant.core import HomeAssistant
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
    async_add_entities(
        AirrexSensor(coordinator, dev, desc)
        for dev in coordinator.devices.values()
        for desc in SENSORS
    )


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
