"""Schalter: Heizen (Bereitschaft/Wohlfühltemperatur) und Tastensperre."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AirrexConfigEntry
from .entity import AirrexEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: AirrexConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[SwitchEntity] = []
    for dev in coordinator.devices.values():
        entities.append(AirrexHeatingSwitch(coordinator, dev))
        entities.append(AirrexLockSwitch(coordinator, dev))
    async_add_entities(entities)


class AirrexHeatingSwitch(AirrexEntity, SwitchEntity):
    """Heizen an/aus, ohne die Heizung auszuschalten.

    An: Solltemperatur auf Wohlfühltemperatur.
    Aus: Solltemperatur auf Bereitschaftstemperatur. Die Heizung bleibt eingeschaltet
    und lässt sich so aus der Ferne wieder starten.
    """

    _attr_name = "Heizen"
    _attr_icon = "mdi:radiator"

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "heating")

    @property
    def available(self) -> bool:
        st = self.state_obj
        return super().available and st is not None and bool(st.power)

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.is_heating_enabled(self.mcu_id)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "wohlfuehltemperatur": self.coordinator.get_comfort_temp(self.mcu_id),
            "bereitschaftstemperatur": self.coordinator.get_standby_temp(self.mcu_id),
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_heating(self.mcu_id, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_heating(self.mcu_id, False)


class AirrexLockSwitch(AirrexEntity, SwitchEntity):
    _attr_name = "Tastensperre"
    _attr_icon = "mdi:lock"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "lock")

    @property
    def is_on(self) -> bool | None:
        st = self.state_obj
        return None if st is None else st.lock

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_lock(self.mcu_id, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_lock(self.mcu_id, False)
