"""Gemeinsame Basis für alle Airrex-Entitäten."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import AirrexDevice, HeaterState
from .const import DOMAIN, MANUFACTURER
from .coordinator import AirrexCoordinator


class AirrexEntity(CoordinatorEntity[AirrexCoordinator]):
    """Basis-Entität eines Airrex-Geräts."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AirrexCoordinator, device: AirrexDevice, key: str) -> None:
        super().__init__(coordinator)
        self.device = device
        self.mcu_id = device.mcu_id
        self._attr_unique_id = f"{device.mcu_id}_{key}"
        connections = set()
        if device.wifi_mac:
            connections.add((CONNECTION_NETWORK_MAC, device.wifi_mac.lower()))
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.mcu_id)},
            connections=connections,
            manufacturer=MANUFACTURER,
            model=device.model or "AH-500i/AH-900i",
            model_id=device.model_name or None,
            name=device.name,
            serial_number=device.serial or None,
        )

    @property
    def state_obj(self) -> HeaterState | None:
        return self.coordinator.states.get(self.mcu_id)

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.is_available(self.mcu_id)
