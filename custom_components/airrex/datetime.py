"""Datum/Uhrzeit: Vorheizen bis."""

from __future__ import annotations

from datetime import datetime, timezone

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from . import AirrexConfigEntry
from .entity import AirrexEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: AirrexConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(AirrexPreheat(coordinator, dev) for dev in coordinator.devices.values())


class AirrexPreheat(AirrexEntity, DateTimeEntity, RestoreEntity):
    """Wann soll es warm sein? Die Heizung startet rechtzeitig vorher."""

    _attr_name = "Warm um"
    _attr_icon = "mdi:clock-start"

    def __init__(self, coordinator, device) -> None:
        super().__init__(coordinator, device, "preheat_until")

    @property
    def available(self) -> bool:
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None or last.state in (None, "unknown", "unavailable"):
            return
        when = dt_util.parse_datetime(last.state)
        if when is not None and when.timestamp() > dt_util.utcnow().timestamp():
            self.coordinator.set_preheat(self.mcu_id, when.timestamp())

    @property
    def native_value(self) -> datetime | None:
        until = self.coordinator.preheat_until.get(self.mcu_id)
        return None if until is None else datetime.fromtimestamp(until, timezone.utc)

    @property
    def extra_state_attributes(self):
        start = self.coordinator.preheat_start(self.mcu_id)
        return {
            "startet_um": None
            if start is None
            else dt_util.as_local(datetime.fromtimestamp(start, timezone.utc)).isoformat(),
            "gestartet": self.coordinator._preheat_started.get(self.mcu_id, False),
        }

    async def async_set_value(self, value: datetime) -> None:
        if value.timestamp() <= dt_util.utcnow().timestamp():
            self.coordinator.set_preheat(self.mcu_id, None)
        else:
            self.coordinator.set_preheat(self.mcu_id, value.timestamp())
