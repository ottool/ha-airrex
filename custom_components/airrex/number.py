"""Zahlen: Abschalttimer, Wohlfühl- und Bereitschaftstemperatur."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode, RestoreNumber
from homeassistant.const import EntityCategory, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AirrexConfigEntry
from .const import DEFAULT_COMFORT_TEMP, DEFAULT_STANDBY_TEMP, MAX_TEMP, MIN_TEMP
from .entity import AirrexEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: AirrexConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[NumberEntity] = []
    for dev in coordinator.devices.values():
        entities.append(AirrexOffTimer(coordinator, dev))
        entities.append(AirrexPresetTemp(coordinator, dev, comfort=True))
        entities.append(AirrexPresetTemp(coordinator, dev, comfort=False))
    async_add_entities(entities)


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


class AirrexPresetTemp(AirrexEntity, RestoreNumber):
    """Temperatur, die der Schalter "Heizen" bei an bzw. aus einstellt."""

    _attr_native_min_value = MIN_TEMP
    _attr_native_max_value = MAX_TEMP
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, device, comfort: bool) -> None:
        super().__init__(coordinator, device, "comfort_temp" if comfort else "standby_temp")
        self._comfort = comfort
        self._attr_name = "Wohlfühltemperatur" if comfort else "Bereitschaftstemperatur"
        self._attr_icon = "mdi:home-thermometer" if comfort else "mdi:snowflake-thermometer"
        self._value = float(DEFAULT_COMFORT_TEMP if comfort else DEFAULT_STANDBY_TEMP)

    @property
    def available(self) -> bool:
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self._value = float(last.native_value)
        self._store()

    def _store(self) -> None:
        target = self.coordinator.comfort_temp if self._comfort else self.coordinator.standby_temp
        target[self.mcu_id] = self._value

    @property
    def native_value(self) -> float:
        if self._comfort:
            return self.coordinator.get_comfort_temp(self.mcu_id)
        return self.coordinator.get_standby_temp(self.mcu_id)

    async def async_set_native_value(self, value: float) -> None:
        old = self._value
        self._value = float(value)
        self._store()
        if self._comfort:
            self.coordinator.note_target_change(self.mcu_id, old, self._value)
        self.coordinator.async_update_listeners()
        await self.coordinator.async_regulate(self.mcu_id, force=True)
