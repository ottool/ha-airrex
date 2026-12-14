"""Thermostat-Entität."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import AirrexConfigEntry
from .const import MAX_TEMP, MIN_TEMP, MODE_MANUAL, MODE_THERMOSTAT
from .entity import AirrexEntity

PRESET_THERMOSTAT = "thermostat"
PRESET_MANUAL = "manuell"
FAN_LOW = "low"
FAN_HIGH = "high"


async def async_setup_entry(
    hass: HomeAssistant, entry: AirrexConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(AirrexClimate(coordinator, dev) for dev in coordinator.devices.values())


class AirrexClimate(AirrexEntity, ClimateEntity):
    """Airrex-Heizer als Thermostat."""

    _attr_name = None
    _attr_hvac_modes = [HVACMode.HEAT, HVACMode.OFF]
    _attr_preset_modes = [PRESET_THERMOSTAT, PRESET_MANUAL]
    _attr_fan_modes = [FAN_LOW, FAN_HIGH]
    _attr_min_temp = MIN_TEMP
    _attr_max_temp = MAX_TEMP
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_translation_key = "heater"

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "climate")

    @property
    def native_temperature_unit(self) -> str:
        st = self.state_obj
        if st is not None and st.fahrenheit:
            return UnitOfTemperature.FAHRENHEIT
        return UnitOfTemperature.CELSIUS

    @property
    def hvac_mode(self) -> HVACMode | None:
        st = self.state_obj
        if st is None or st.power is None:
            return None
        return HVACMode.HEAT if st.power else HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction | None:
        st = self.state_obj
        if st is None or st.power is None:
            return None
        if not st.power:
            return HVACAction.OFF
        if st.burning:
            return HVACAction.HEATING
        return HVACAction.IDLE

    @property
    def native_current_temperature(self) -> float | None:
        if self.coordinator.external_sensor:
            ext = self.coordinator.external_temperature()
            if ext is not None:
                return ext
        st = self.state_obj
        return st.current_temp if st else None

    @property
    def native_target_temperature(self) -> float | None:
        st = self.state_obj
        if st is None:
            return None
        if self.coordinator.is_regulated(self.mcu_id):
            return self.coordinator.target_for_climate(self.mcu_id)
        if st.mode != MODE_THERMOSTAT:
            return None
        return self.coordinator.target_for_climate(self.mcu_id)

    @property
    def target_temperature_step(self) -> float:
        return 0.5 if self.coordinator.is_regulated(self.mcu_id) else 1

    @property
    def preset_mode(self) -> str | None:
        st = self.state_obj
        if st is None or st.mode is None:
            return None
        return PRESET_MANUAL if st.mode == MODE_MANUAL else PRESET_THERMOSTAT

    @property
    def fan_mode(self) -> str | None:
        # Laufende Stufe (bei Flamme an der Drehzahl erkannt), sonst Einstellung
        stage = self.coordinator.live_stage(self.mcu_id)
        if stage not in (1, 2):
            return None
        return FAN_HIGH if stage == 2 else FAN_LOW

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        st = self.state_obj
        if st is None:
            return {}
        attrs = {
            "fehler": st.error_text,
            "tankstand_prozent": st.fuel_percent,
            "temperatur_unter_messbereich": st.current_temp_low,
        }
        if self.coordinator.is_regulated(self.mcu_id):
            attrs["geraet_solltemperatur"] = st.config_temp
            attrs["geraet_raumtemperatur"] = st.current_temp
            attrs["sparbetrieb"] = self.coordinator.eco.get(self.mcu_id, False)
            attrs["externer_fuehler"] = self.coordinator.external_sensor
        return attrs

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self.coordinator.async_set_power(self.mcu_id, hvac_mode == HVACMode.HEAT)

    async def async_turn_on(self) -> None:
        await self.coordinator.async_set_power(self.mcu_id, True)

    async def async_turn_off(self) -> None:
        await self.coordinator.async_set_power(self.mcu_id, False)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (mode := kwargs.get(ATTR_HVAC_MODE)) is not None:
            await self.async_set_hvac_mode(mode)
        if (temp := kwargs.get(ATTR_TEMPERATURE)) is not None:
            if self.coordinator.is_regulated(self.mcu_id):
                # Regelung: Wohlfühltemperatur setzen und Heizen einschalten
                # (Bereitschaftstemperatur oder darunter = Heizen aus)
                temp = float(temp)
                standby = self.coordinator.get_standby_temp(self.mcu_id)
                if temp > standby:
                    self.coordinator.note_target_change(
                        self.mcu_id, self.coordinator.get_comfort_temp(self.mcu_id), temp
                    )
                    self.coordinator.comfort_temp[self.mcu_id] = temp
                await self.coordinator.async_set_heating(self.mcu_id, temp > standby)
            else:
                await self.coordinator.async_set_temperature(self.mcu_id, float(temp))

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        mode = MODE_MANUAL if preset_mode == PRESET_MANUAL else MODE_THERMOSTAT
        await self.coordinator.async_set_mode(self.mcu_id, mode)

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        await self.coordinator.async_set_stage(self.mcu_id, fan_mode == FAN_HIGH)


# Ältere HA-Versionen (vor 2026.x) kennen die native_*-Eigenschaften noch nicht.
# Nach der Klassendefinition zuweisen, damit neuere Versionen nicht warnen.
if not hasattr(ClimateEntity, "native_current_temperature"):
    AirrexClimate.temperature_unit = AirrexClimate.native_temperature_unit  # type: ignore[assignment]
    AirrexClimate.current_temperature = AirrexClimate.native_current_temperature  # type: ignore[assignment]
    AirrexClimate.target_temperature = AirrexClimate.native_target_temperature  # type: ignore[assignment]
