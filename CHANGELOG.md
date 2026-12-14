# Changelog

## 0.3.1

- Refuel log: entries within 15 minutes without burner time in between are merged into one
  refuel (e.g. 20 l + 5 l from two buttons), so combinations do not distort the measurement.

## 0.3.0

- **Refuel log:** new actions `airrex.tanken` (litres, default 20, optional price per litre,
  "filled up") and `airrex.tankinhalt_setzen`. New sensors: diesel in tank, range, burner hours,
  refuelled total, fuel cost, measured consumption. Stored per heater, survives restarts.
- The consumption estimate uses the measured consumption once there is enough data.
- **External thermostat:** optional temperature sensor in the options, with switching gap.
- **Economy mode** (switch "Sparbetrieb"): keeps the heater's target just above its room
  reading so it runs on LO instead of HI.
- Fix: in thermostat mode with a cold room and a high comfort temperature the heater stayed on
  HI. Cause is the heater's own stage logic (large gap = HI); economy mode avoids it. The
  "Leistungsstufe" sensor now explains that it shows the manual mode setting.
- Options: tank size (AH-500i 45 l, AH-900i 70 l).
- Comfort temperature can be set in 0.5 °C steps (used by the external thermostat).

## 0.2.1

- Default standby temperature 0 °C.

## 0.2.0

- Fuel consumption sensors, heating switch with standby, remote off blocked by default.
