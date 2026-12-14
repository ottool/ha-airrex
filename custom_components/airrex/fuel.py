"""Tankbuch: Tankvorgänge, Brennstunden und echter Verbrauch.

Pro Gerät wird gespeichert:
- jeder Tankvorgang (Zeit, Liter, optional Preis pro Liter, ob voll getankt)
- Brennstunden insgesamt (Zeit mit Flamme)
- geschätzter Tankinhalt in Litern

Echter Verbrauch = getankte Liter seit dem ersten Tankvorgang (ohne diesen)
geteilt durch die Brennstunden seit dem ersten Tankvorgang bis zum letzten.
Wer immer gleich viel nachtankt (auch halbe Kanister), bekommt so mit der Zeit
einen guten Mittelwert. Zwischen zwei Volltankungen ist der Wert exakt.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN, MIN_HOURS_REAL_RATE

STORAGE_VERSION = 1
SAVE_DELAY_S = 60
# Längere Lücken (z. B. Neustart, Verbindung weg) nicht als Brennzeit zählen
MAX_GAP_S = 600
MAX_REFUELS_KEPT = 200
# Mehrere Einträge kurz hintereinander (z. B. 20 l + 5 l) gelten als ein Tankvorgang
MERGE_WINDOW_S = 900


@dataclass
class DeviceFuel:
    """Tankbuch eines Geräts."""

    burn_seconds: float = 0.0
    tank_liters: float | None = None
    refuels: list[dict[str, Any]] = field(default_factory=list)
    # Brennsekunden-Stand beim ersten Tankvorgang (Bezugspunkt)
    ref_burn_seconds: float | None = None
    # Brennsekunden-Stand beim letzten Tankvorgang
    last_refuel_burn_seconds: float | None = None
    # zuletzt gemeldeter Tankstellenpreis (Aktion preis_setzen), €/l
    current_price: float | None = None
    current_price_time: float | None = None
    last_sample: float | None = None
    last_burning: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "burn_seconds": self.burn_seconds,
            "tank_liters": self.tank_liters,
            "refuels": self.refuels[-MAX_REFUELS_KEPT:],
            "ref_burn_seconds": self.ref_burn_seconds,
            "last_refuel_burn_seconds": self.last_refuel_burn_seconds,
            "current_price": self.current_price,
            "current_price_time": self.current_price_time,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DeviceFuel:
        return cls(
            burn_seconds=float(data.get("burn_seconds", 0.0)),
            tank_liters=data.get("tank_liters"),
            refuels=list(data.get("refuels", [])),
            ref_burn_seconds=data.get("ref_burn_seconds"),
            last_refuel_burn_seconds=data.get("last_refuel_burn_seconds"),
            current_price=data.get("current_price"),
            current_price_time=data.get("current_price_time"),
        )

    # --------------------------------------------------------------
    # Auswertung
    # --------------------------------------------------------------

    @property
    def burn_hours(self) -> float:
        return self.burn_seconds / 3600

    @property
    def refueled_total(self) -> float:
        return sum(float(r["liters"]) for r in self.refuels)

    @property
    def cost_total(self) -> float | None:
        priced = [r for r in self.refuels if r.get("price") is not None]
        if not priced:
            return None
        return sum(float(r["liters"]) * float(r["price"]) for r in priced)

    @property
    def last_price(self) -> float | None:
        for r in reversed(self.refuels):
            if r.get("price") is not None:
                return float(r["price"])
        return None

    @property
    def measured_hours(self) -> float:
        if self.ref_burn_seconds is None or self.last_refuel_burn_seconds is None:
            return 0.0
        return max(0.0, self.last_refuel_burn_seconds - self.ref_burn_seconds) / 3600

    @property
    def measured_liters(self) -> float:
        """Getankte Liter nach dem ersten Tankvorgang."""
        return sum(float(r["liters"]) for r in self.refuels[1:])

    @property
    def real_rate(self) -> float | None:
        hours = self.measured_hours
        if hours < MIN_HOURS_REAL_RATE or self.measured_liters <= 0:
            return None
        return self.measured_liters / hours


class FuelBook:
    """Hält das Tankbuch aller Geräte eines Kontos und speichert es."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.tankbuch"
        )
        self.devices: dict[str, DeviceFuel] = {}

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        for mcu_id, dev in (data.get("devices") or {}).items():
            self.devices[mcu_id] = DeviceFuel.from_dict(dev)

    def get(self, mcu_id: str) -> DeviceFuel:
        return self.devices.setdefault(mcu_id, DeviceFuel())

    def _data(self) -> dict[str, Any]:
        return {"devices": {k: v.as_dict() for k, v in self.devices.items()}}

    def schedule_save(self) -> None:
        self._store.async_delay_save(self._data, SAVE_DELAY_S)

    async def async_save(self) -> None:
        await self._store.async_save(self._data())

    def sample(self, mcu_id: str, burning: bool, rate_lph: float, now: float | None = None) -> None:
        """Brennzeit und Tankinhalt fortschreiben. Bei jedem neuen Status aufrufen."""
        now = time.time() if now is None else now
        dev = self.get(mcu_id)
        if dev.last_sample is not None and dev.last_burning:
            gap = now - dev.last_sample
            if 0 < gap <= MAX_GAP_S:
                dev.burn_seconds += gap
                if dev.tank_liters is not None and rate_lph > 0:
                    dev.tank_liters = max(0.0, dev.tank_liters - rate_lph * gap / 3600)
                self.schedule_save()
        dev.last_sample = now
        dev.last_burning = burning

    def refuel(
        self,
        mcu_id: str,
        liters: float,
        capacity: float,
        price: float | None = None,
        full: bool = False,
        tank_estimate: float | None = None,
    ) -> DeviceFuel:
        dev = self.get(mcu_id)
        now = time.time()
        last = dev.refuels[-1] if dev.refuels else None
        if (
            last is not None
            and now - float(last["time"]) <= MERGE_WINDOW_S
        ):
            # Kombination (z. B. 20 l + 5 l): zum letzten Tankvorgang addieren
            old_l = float(last["liters"])
            new_l = old_l + float(liters)
            if price is not None:
                old_p = last.get("price")
                last["price"] = round(
                    float(price)
                    if old_p is None
                    else (old_l * float(old_p) + float(liters) * float(price)) / new_l,
                    3,
                )
            last["liters"] = round(new_l, 2)
            last["full"] = bool(last.get("full")) or bool(full)
            last["time"] = now
        else:
            if dev.ref_burn_seconds is None:
                dev.ref_burn_seconds = dev.burn_seconds
            dev.last_refuel_burn_seconds = dev.burn_seconds
            dev.refuels.append(
                {
                    "time": now,
                    "liters": round(float(liters), 2),
                    "price": None if price is None else round(float(price), 3),
                    "full": bool(full),
                }
            )
        if full:
            dev.tank_liters = capacity
        else:
            base = dev.tank_liters if dev.tank_liters is not None else tank_estimate
            dev.tank_liters = min(capacity, (base or 0.0) + float(liters))
        self.schedule_save()
        return dev

    def set_tank(self, mcu_id: str, liters: float) -> None:
        self.get(mcu_id).tank_liters = max(0.0, float(liters))
        self.schedule_save()

    def set_price(self, mcu_id: str, price: float) -> None:
        dev = self.get(mcu_id)
        dev.current_price = round(float(price), 3)
        dev.current_price_time = time.time()
        self.schedule_save()

    def reset(self, mcu_id: str) -> None:
        self.devices[mcu_id] = DeviceFuel()
        self.schedule_save()
