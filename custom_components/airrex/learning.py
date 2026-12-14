"""Lernende Regelung für den externen Thermostat.

Ähnlich wie die zeitbasierte Kalibrierung von Better Thermostat, aber einfach und
nachvollziehbar (kein neuronales Netz): Pro Heizzyklus wird gemessen,

- wie weit die Temperatur nach dem Abschalten noch steigt (Überschwingen),
- wie weit sie nach dem Einschalten noch fällt, bis die Wärme ankommt (Nachlauf),
- wie schnell der Raum aufheizt (K/h).

Daraus werden die Schaltpunkte verschoben: früher aus, wenn es nachheizt, früher an,
wenn es nachfällt. Dazu kommen Mindestlauf- und Mindestpausenzeiten gegen häufiges
Takten. Werte werden als gleitender Mittelwert gelernt und gespeichert.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STORAGE_VERSION = 1
ALPHA = 0.3  # Gewicht eines neuen Zyklus
OBSERVE_MAX_S = 45 * 60  # so lange nach dem Schalten beobachten
MAX_OVERSHOOT = 1.5
MAX_UNDERSHOOT = 1.5
MIN_ON_S = 10 * 60
MIN_OFF_S = 5 * 60
# Notbremse: Mindestzeiten ignorieren, wenn so weit daneben
EMERGENCY_K = 1.0


@dataclass
class DeviceLearn:
    overshoot: float | None = None
    undershoot: float | None = None
    rate_kph: float | None = None
    cycles: int = 0
    starts: list[float] = field(default_factory=list)
    # Hallenmodell: Auskühlen dT/dt = -k (T - T_aussen), Heizen + p
    k_per_h: float | None = None
    p_kph: float | None = None
    k_samples: int = 0
    p_samples: int = 0
    # laufende Beobachtung (nicht gespeichert)
    phase: str | None = None  # "on" oder "off"
    phase_since: float = 0.0
    switch_temp: float | None = None
    extreme: float | None = None
    observing: bool = False
    on_min_time: float | None = None
    # Messfenster für das Hallenmodell (nicht gespeichert)
    win_burning: bool | None = None
    win_start: tuple[float, float, float] | None = None  # (t, T, T_aussen)
    win_out_sum: float = 0.0
    win_in_sum: float = 0.0
    win_n: int = 0
    win_phase_since: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "overshoot": self.overshoot,
            "undershoot": self.undershoot,
            "rate_kph": self.rate_kph,
            "cycles": self.cycles,
            "starts": self.starts[-50:],
            "k_per_h": self.k_per_h,
            "p_kph": self.p_kph,
            "k_samples": self.k_samples,
            "p_samples": self.p_samples,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> DeviceLearn:
        return cls(
            overshoot=d.get("overshoot"),
            undershoot=d.get("undershoot"),
            rate_kph=d.get("rate_kph"),
            cycles=int(d.get("cycles", 0)),
            starts=list(d.get("starts", [])),
            k_per_h=d.get("k_per_h"),
            p_kph=d.get("p_kph"),
            k_samples=int(d.get("k_samples", 0)),
            p_samples=int(d.get("p_samples", 0)),
        )

    @property
    def stop_offset(self) -> float:
        """So viel vor der Wohlfühltemperatur abschalten."""
        return min(MAX_OVERSHOOT, max(0.0, self.overshoot or 0.0))

    @property
    def start_offset(self) -> float:
        """So viel früher einschalten."""
        return min(MAX_UNDERSHOOT, max(0.0, self.undershoot or 0.0))

    def cycles_per_hour(self, now: float | None = None) -> float:
        now = time.time() if now is None else now
        recent = [t for t in self.starts if now - t <= 7200]
        return round(len(recent) / 2, 1)


# Startwerte, bis gelernt wurde
DEFAULT_K = 0.08  # 1/h, Auskühlzeitkonstante 12,5 h
DEFAULT_P = 4.0  # K/h Heizleistung bei gleicher Innen- und Außentemperatur
# Auskühlen: erste Zeit nach dem Abschalten nicht werten (warme Luft fällt schnell,
# interessant ist die Gebäudemasse), dann in Fenstern von 1 bis 2 Stunden messen
COOL_SKIP_S = 45 * 60
COOL_MIN_WINDOW_S = 60 * 60
COOL_MAX_WINDOW_S = 2 * 3600
# Heizen: Anlauf nicht werten, kurze Läufe reichen (Gewichtung nach Dauer)
SKIP_AFTER_START_S = 5 * 60
HEAT_MIN_WINDOW_S = 8 * 60


def preheat_hours(
    t_in: float, t_out: float, target: float, k: float, p: float
) -> float | None:
    """Zeit bis zur Zieltemperatur. None = mit dieser Heizleistung nicht erreichbar."""
    if t_in >= target:
        return 0.0
    if k <= 0:
        return (target - t_in) / p if p > 0 else None
    t_eq = t_out + p / k  # Temperatur, bei der Heizleistung und Verlust gleich sind
    if t_eq <= target:
        return None
    return -math.log((t_eq - target) / (t_eq - t_in)) / k


def _ema(old: float | None, new: float) -> float:
    return new if old is None else old + ALPHA * (new - old)


class Learner:
    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}.regelung"
        )
        self.devices: dict[str, DeviceLearn] = {}

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        for k, v in (data.get("devices") or {}).items():
            self.devices[k] = DeviceLearn.from_dict(v)

    def get(self, mcu_id: str) -> DeviceLearn:
        return self.devices.setdefault(mcu_id, DeviceLearn())

    def _data(self) -> dict[str, Any]:
        return {"devices": {k: v.as_dict() for k, v in self.devices.items()}}

    def _save(self) -> None:
        self._store.async_delay_save(self._data, 30)

    async def async_save(self) -> None:
        await self._store.async_save(self._data())

    def reset(self, mcu_id: str) -> None:
        self.devices[mcu_id] = DeviceLearn()
        self._save()

    # ------------------------------------------------------------------

    def decide(
        self,
        mcu_id: str,
        demand: bool,
        temp: float,
        target: float,
        hysteresis: float,
        now: float | None = None,
        learning: bool = True,
        min_on_s: float = MIN_ON_S,
        min_off_s: float = MIN_OFF_S,
        hold: float = 0.0,
    ) -> bool:
        """Wärmebedarf mit gelernten Schaltpunkten und Taktschutz bestimmen."""
        now = time.time() if now is None else now
        dev = self.get(mcu_id)
        start_offset = dev.start_offset if learning else 0.0
        stop_offset = dev.stop_offset if learning else 0.0
        on_at = min(target - 0.1, target - hysteresis + start_offset)
        off_at = target + hold - stop_offset
        since = now - dev.phase_since if dev.phase else 1e9
        if demand:
            if temp >= off_at and (since >= min_on_s or temp >= target + hold + EMERGENCY_K):
                return False
            return True
        if temp <= on_at and (
            since >= min_off_s or temp <= target - hysteresis - EMERGENCY_K
        ):
            return True
        return False

    def observe(self, mcu_id: str, demand: bool, temp: float, now: float | None = None) -> None:
        """Bei jedem Messwert aufrufen. Erkennt Schaltvorgänge und lernt daraus."""
        now = time.time() if now is None else now
        dev = self.get(mcu_id)
        phase = "on" if demand else "off"
        if dev.phase != phase:
            self._finish(dev, now, temp)
            if phase == "on" and dev.phase is not None:
                dev.starts.append(now)
                dev.cycles += 1
            dev.phase = phase
            dev.phase_since = now
            dev.switch_temp = temp
            dev.extreme = temp
            dev.on_min_time = now
            dev.observing = True
            self._save()
            return
        if not dev.observing or dev.switch_temp is None or dev.extreme is None:
            return
        if now - dev.phase_since > OBSERVE_MAX_S:
            self._finish(dev, now, temp)
            return
        if phase == "off":
            # Überschwingen: Maximum nach dem Abschalten, Ende wenn es wieder fällt
            if temp > dev.extreme:
                dev.extreme = temp
            elif temp <= dev.extreme - 0.3:
                self._finish(dev, now, temp)
        else:
            # Nachlauf: Minimum nach dem Einschalten, Ende wenn es wieder steigt
            if temp < dev.extreme:
                dev.extreme = temp
                dev.on_min_time = now
            elif temp >= dev.extreme + 0.3:
                self._finish(dev, now, temp)

    def _finish(self, dev: DeviceLearn, now: float, temp: float) -> None:
        if not dev.observing or dev.switch_temp is None or dev.extreme is None:
            dev.observing = False
            return
        if dev.phase == "off":
            dev.overshoot = round(_ema(dev.overshoot, max(0.0, dev.extreme - dev.switch_temp)), 2)
        elif dev.phase == "on":
            dev.undershoot = round(
                _ema(dev.undershoot, max(0.0, dev.switch_temp - dev.extreme)), 2
            )
        dev.observing = False
        self._save()

    def note_heating_rate(self, mcu_id: str, temp: float, now: float | None = None) -> None:
        """Aufheizrate am Ende einer Heizphase (vom Minimum bis jetzt)."""
        now = time.time() if now is None else now
        dev = self.get(mcu_id)
        if dev.phase != "on" or dev.on_min_time is None or dev.extreme is None:
            return
        hours = (now - dev.on_min_time) / 3600
        if hours < 0.1:
            return
        rate = (temp - dev.extreme) / hours
        if rate > 0:
            dev.rate_kph = round(_ema(dev.rate_kph, rate), 2)
            self._save()


    # ------------------------------------------------------------------
    # Hallenmodell: Dämmung (Auskühlen) und Heizleistung
    # ------------------------------------------------------------------

    def model(self, mcu_id: str) -> tuple[float, float]:
        dev = self.get(mcu_id)
        return (dev.k_per_h or DEFAULT_K, dev.p_kph or DEFAULT_P)

    def observe_thermal(
        self,
        mcu_id: str,
        burning: bool,
        t_in: float | None,
        t_out: float | None,
        now: float | None = None,
    ) -> None:
        """Bei jedem Messwert aufrufen. Lernt aus Phasen ohne und mit Flamme."""
        if t_in is None or t_out is None:
            return
        now = time.time() if now is None else now
        dev = self.get(mcu_id)
        if dev.win_burning is None or dev.win_burning != burning or dev.win_start is None:
            self._close_window(dev, now, t_in)
            dev.win_burning = burning
            dev.win_phase_since = now
            dev.win_start = (now, t_in, t_out)
            dev.win_out_sum = dev.win_in_sum = 0.0
            dev.win_n = 0
            return
        skip = SKIP_AFTER_START_S if burning else COOL_SKIP_S
        if now - dev.win_phase_since < skip:
            # Anlauf bzw. erste Abkühlung nicht werten, Fenster nachziehen
            dev.win_start = (now, t_in, t_out)
            return
        dev.win_out_sum += t_out
        dev.win_in_sum += t_in
        dev.win_n += 1
        if not burning and now - dev.win_start[0] >= COOL_MAX_WINDOW_S:
            self._close_window(dev, now, t_in)
            dev.win_start = (now, t_in, t_out)
            dev.win_out_sum = dev.win_in_sum = 0.0
            dev.win_n = 0

    def _close_window(self, dev: DeviceLearn, now: float, t_in: float) -> None:
        if dev.win_start is None or dev.win_n == 0 or dev.win_burning is None:
            return
        t0, temp0, _ = dev.win_start
        hours = (now - t0) / 3600
        if now - t0 < (HEAT_MIN_WINDOW_S if dev.win_burning else COOL_MIN_WINDOW_S):
            return
        out = dev.win_out_sum / dev.win_n
        if not dev.win_burning:
            # Auskühlen: k aus dem Abstand zur Außentemperatur
            d0, d1 = temp0 - out, t_in - out
            if d0 < 2 or d1 <= 0.3 or d1 >= d0:
                return
            k = math.log(d0 / d1) / hours
            if 0.005 < k < 2:
                dev.k_per_h = round(_ema(dev.k_per_h, k), 4)
                dev.k_samples += 1
                self._save()
        else:
            k = dev.k_per_h or DEFAULT_K
            mean_in = dev.win_in_sum / dev.win_n
            p = (t_in - temp0) / hours + k * (mean_in - out)
            if 0.2 < p < 50:
                # kurze Läufe zählen weniger: 30 Minuten = volles Gewicht
                weight = min(1.0, hours * 2)
                old = dev.p_kph
                dev.p_kph = round(
                    p if old is None else old + ALPHA * weight * (p - old), 2
                )
                dev.p_samples += 1
                self._save()

    def preheat_hours(
        self, mcu_id: str, t_in: float, t_out: float, target: float
    ) -> float | None:
        k, p = self.model(mcu_id)
        return preheat_hours(t_in, t_out, target, k, p)


    def release_min_times(self, mcu_id: str) -> None:
        """Mindestlauf- und Mindestpausenzeit einmalig aufheben (Ziel bewusst geändert)."""
        dev = self.get(mcu_id)
        dev.phase_since = 0.0
