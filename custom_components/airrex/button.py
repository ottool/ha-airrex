"""Knöpfe."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AirrexConfigEntry
from .entity import AirrexEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: AirrexConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(AirrexResetLearning(coordinator, dev) for dev in coordinator.devices.values())


class AirrexResetLearning(AirrexEntity, ButtonEntity):
    """Gelernte Werte der Regelung löschen, z. B. nach Umstellen der Heizung."""

    _attr_name = "Regelung neu lernen"
    _attr_icon = "mdi:school-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "reset_learning")

    @property
    def available(self) -> bool:
        return True

    async def async_press(self) -> None:
        self.coordinator.learner.reset(self.mcu_id)
        self.coordinator.async_update_listeners()
