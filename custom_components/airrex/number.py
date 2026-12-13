"""Zahl: Abschalttimer."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AirrexConfigEntry
from .entity import AirrexEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: AirrexConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(AirrexOffTimer(coordinator, dev) for dev in coordinator.devices.values())


class AirrexOffTimer(AirrexEntity, NumberEntity):
    """Abschalttimer in Minuten, 0 = aus. Das Gerät erlaubt mindestens 30 Minuten."""

    _attr_name = "Abschalttimer setzen"
    _attr_icon = "mdi:timer-cog-outline"
    _attr_native_min_value = 0
    _attr_native_max_value = 720
    _attr_native_step = 30
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "off_timer_set")

    @property
    def native_value(self) -> float | None:
        st = self.state_obj
        return None if st is None or st.off_timer is None else float(st.off_timer)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_off_timer(self.mcu_id, int(value))
