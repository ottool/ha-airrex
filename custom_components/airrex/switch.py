"""Schalter: Tastensperre."""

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
    async_add_entities(AirrexLockSwitch(coordinator, dev) for dev in coordinator.devices.values())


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
