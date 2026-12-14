"""Binärsensoren."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AirrexConfigEntry
from .api import HeaterState
from .entity import AirrexEntity


@dataclass(frozen=True, kw_only=True)
class AirrexBinaryDescription(BinarySensorEntityDescription):
    value_fn: Callable[[HeaterState], bool | None]


BINARY_SENSORS: tuple[AirrexBinaryDescription, ...] = (
    AirrexBinaryDescription(
        key="problem",
        name="Störung",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda st: None if st.error_code is None else st.error_code != 0,
    ),
    AirrexBinaryDescription(
        key="burning",
        name="Flamme",
        icon="mdi:fire",
        device_class=BinarySensorDeviceClass.HEAT,
        value_fn=lambda st: None if st.burning is None else st.burning > 0,
    ),
    AirrexBinaryDescription(
        key="fuel_low",
        name="Tank fast leer",
        icon="mdi:fuel",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda st: None
        if st.fuel_level is None or st.fuel_level not in range(0, 6)
        else st.fuel_level <= 1,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: AirrexConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        AirrexBinarySensor(coordinator, dev, desc)
        for dev in coordinator.devices.values()
        for desc in BINARY_SENSORS
    ]
    entities += [AirrexCloudConnected(coordinator, dev) for dev in coordinator.devices.values()]
    entities += [AirrexRemoteStartPossible(coordinator, dev) for dev in coordinator.devices.values()]
    entities.extend(AirrexCoBinary(coordinator, dev) for dev in coordinator.devices.values())
    async_add_entities(entities)


class AirrexBinarySensor(AirrexEntity, BinarySensorEntity):
    entity_description: AirrexBinaryDescription

    def __init__(self, coordinator, device, description: AirrexBinaryDescription) -> None:
        super().__init__(coordinator, device, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        st = self.state_obj
        return None if st is None else self.entity_description.value_fn(st)


class AirrexCloudConnected(AirrexEntity, BinarySensorEntity):
    """Ist das Gerät über die Cloud erreichbar?"""

    _attr_name = "Online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "online")

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.is_available(self.mcu_id)


class AirrexRemoteStartPossible(AirrexEntity, BinarySensorEntity):
    """An, solange die Heizung eingeschaltet ist und sich per Solltemperatur starten lässt."""

    _attr_name = "Fernstart möglich"
    _attr_icon = "mdi:remote"

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "remote_start")

    @property
    def is_on(self) -> bool | None:
        st = self.state_obj
        return None if st is None or st.power is None else st.power


class AirrexCoBinary(AirrexEntity, BinarySensorEntity):
    """CO-Alarm vom eingestellten Melder (schaltet die Heizung ab)."""

    _attr_name = "CO-Alarm"
    _attr_icon = "mdi:molecule-co"
    _attr_device_class = BinarySensorDeviceClass.CO

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "co_alarm")

    @property
    def available(self) -> bool:
        return bool(self.coordinator.co_sensor)

    @property
    def is_on(self) -> bool:
        return self.coordinator.co_alarm_now()

    @property
    def extra_state_attributes(self):
        return {"melder": self.coordinator.co_sensor}
