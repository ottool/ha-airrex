"""Schalter: Heizen (Bereitschaft/Wohlfühltemperatur) und Tastensperre."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import AirrexConfigEntry
from .entity import AirrexEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: AirrexConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[SwitchEntity] = []
    for dev in coordinator.devices.values():
        entities.append(AirrexHeatingSwitch(coordinator, dev))
        entities.append(AirrexEcoSwitch(coordinator, dev))
        entities.append(AirrexLockSwitch(coordinator, dev))
    async_add_entities(entities)


class AirrexHeatingSwitch(AirrexEntity, SwitchEntity, RestoreEntity):
    """Heizen an/aus, ohne die Heizung auszuschalten.

    An: Solltemperatur auf Wohlfühltemperatur.
    Aus: Solltemperatur auf Bereitschaftstemperatur. Die Heizung bleibt eingeschaltet
    und lässt sich so aus der Ferne wieder starten.
    """

    _attr_name = "Heizen"
    _attr_icon = "mdi:radiator"

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "heating")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Für die Regelung (Sparbetrieb/externer Thermostat) merken, ob Heizen an war
        last = await self.async_get_last_state()
        if last is not None and last.state in ("on", "off"):
            self.coordinator.heating_on.setdefault(self.mcu_id, last.state == "on")

    @property
    def available(self) -> bool:
        st = self.state_obj
        return super().available and st is not None and bool(st.power)

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.is_heating_enabled(self.mcu_id)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {
            "wohlfuehltemperatur": self.coordinator.get_comfort_temp(self.mcu_id),
            "bereitschaftstemperatur": self.coordinator.get_standby_temp(self.mcu_id),
        }
        if self.coordinator.external_sensor:
            attrs["externer_fuehler"] = self.coordinator.external_sensor
            attrs["externe_temperatur"] = self.coordinator.external_temperature()
            attrs["waermebedarf"] = self.coordinator._demand.get(self.mcu_id, False)
        return attrs

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_heating(self.mcu_id, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_heating(self.mcu_id, False)


class AirrexEcoSwitch(AirrexEntity, SwitchEntity, RestoreEntity):
    """Sparbetrieb.

    Regelart „Manuell LO“: an = Leise, immer LO, auch beim Aufheizen.
    Aus = Aufheizen auf HI bis zum Ziel, dann auf LO halten.
    Regelart „Thermostat des Geräts“: Solltemperatur des Geräts nur knapp über der
    Raumtemperatur, damit es LO wählt (wirkt ab Steuerungsfirmware 16 nicht mehr).
    """

    _attr_name = "Sparbetrieb"

    @property
    def extra_state_attributes(self):
        if self.coordinator.manual_lo_control:
            return {"wirkung": "an: leise, immer LO; aus: Aufheizen auf HI bis zum Ziel, dann LO halten"}
        return {"wirkung": "Gerätesoll knapp über Raumtemperatur"}
    _attr_icon = "mdi:leaf"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "eco")

    @property
    def available(self) -> bool:
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state == "on":
            self.coordinator.eco[self.mcu_id] = True

    @property
    def is_on(self) -> bool:
        return self.coordinator.eco.get(self.mcu_id, False)

    async def _set(self, on: bool) -> None:
        heating = self.coordinator.is_heating_enabled(self.mcu_id)
        if heating is not None and not self.coordinator.is_regulated(self.mcu_id):
            self.coordinator.heating_on[self.mcu_id] = heating
        self.coordinator.eco[self.mcu_id] = on
        self.coordinator.async_update_listeners()
        if self.coordinator.is_regulated(self.mcu_id):
            await self.coordinator.async_regulate(self.mcu_id, force=True)
        elif self.coordinator.heating_on.get(self.mcu_id):
            # Zurück zum normalen Betrieb: direkt auf die Wohlfühltemperatur
            await self.coordinator.async_set_heating(self.mcu_id, True)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)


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
