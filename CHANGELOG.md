# Changelog

## 0.8.1

- Room model learns from real-life cycles: heating power from short runs (from 8 minutes after
  a 5 minute start-up, weighted by duration), cool-down time from 1 to 2 hour windows after
  skipping the first 45 minutes (fast air cooling would otherwise make the insulation look
  worse than it is). Before, runs of 15 to 20 minutes and cool-downs under 6 hours were not
  evaluated at all.

## 0.8.0

- **Heat up on HI, hold on LO** (control mode "Manual LO"): when it is more than 1 K (option)
  below the comfort temperature at start, the heater runs HI up to the target. At the target it
  keeps running on LO and only stops at target + 0.5 K (option "Auf LO halten bis Ziel plus").
  If LO cannot hold the temperature, it goes back to HI. Smaller top-ups run on LO.
- Switch "Sparbetrieb" in "Manual LO": on = quiet, always LO, also while heating up.

## 0.7.1

- Changing the comfort temperature by hand now takes effect immediately: the minimum pause
  and minimum run time are lifted once, so raising the target right after the heater stopped
  restarts it at once instead of after the pause.

## 0.7.0

- **HI for heating up** (control mode "Manual LO"): more than X K below the comfort
  temperature the heater runs HI, closer to the target LO. Option "HI zum Aufheizen ab",
  default 2 K, 0 = always LO.
- Fewer beeps: the LO correction after ignition now waits 4 minutes (the heater ignores LO in
  that phase anyway) and then retries at most every 2 minutes.

## 0.6.2

- LO correction after ignition: observed that firmware 16 ignores LO for about 2 to 3 minutes
  after ignition, then accepts it. The correction now retries every 60 seconds until the burner
  speed shows LO, with a short pause between the two key presses and no double presses from
  parallel updates.

## 0.6.1

- Manual LO: firmware 16 runs HI after ignition even though LO is set. The integration now
  detects this from the burner speed and presses HI and LO again once, which makes the heater
  really switch to LO (tested: 3750 to 3190 rpm).

## 0.6.0

- **Control mode "Manual LO"** (options, section thermostat): on heat demand the heater runs in
  manual mode on LO, without demand it goes to thermostat at the standby temperature (flame
  off, remote start kept). Tested on an AH-500i with controller firmware 16, which only runs HI
  in auto mode: switching to manual remotely ignites it, thermostat 0 °C stops it.
- LO/HI is set with the arrow commands in manual mode (like the keys on the heater), with
  confirmation, falling back to the old command.
- **Live stage** detected from the burner speed (AH-500i: LO about 3200, HI about 3700 rpm).
  New sensor "Stufe läuft", climate fan mode and the fuel estimate use it.

## 0.5.0

- **Preheat:** entity "Warm um" and actions `airrex.vorheizen` / `airrex.vorheizen_abbrechen`.
  Heating starts early enough to reach the comfort temperature at that time (plus 15 % and
  5 minutes buffer). Sensors "Vorheizzeit" and "Vorheizen startet".
- **Room model:** learns how fast the room cools down (sensor "Auskühlzeit", a measure for the
  insulation) and how fast the heater warms it up (sensor "Heizleistung"), taking the outdoor
  temperature into account. Outdoor source selectable in the options (weather entity or
  sensor, default: the first weather entity).
- GitHub Actions: tests, hassfest and HACS validation; releases with notes from this changelog.

## 0.4.1

- New name **Airrex-HA** and own icon (shipped in `brand/`, shown from Home Assistant 2026.3).

## 0.4.0

- **Learning external thermostat:** learns per cycle how far the temperature keeps rising
  after stopping (overshoot) and keeps falling after starting (lag), and shifts the switching
  points accordingly. Minimum run time 10 min and minimum pause 5 min against short cycling
  (ignored when more than 1 °C off). Diagnostic sensors: learned overshoot, learned lag,
  heating rate (K/h), cycles per hour. Action `airrex.regelung_zuruecksetzen`.
- **CO shutdown:** choose a CO detector (binary sensor or ppm sensor with limit) in the
  options. On alarm the heater is switched off immediately (even if remote off is blocked),
  heating is locked, a notification and the event `airrex_co_alarm` are created. New binary
  sensor "CO-Alarm".
- **Options in sections:** tank/consumption/price, external thermostat/learning, safety.
  Learning on/off, minimum run time and pause are adjustable. Button "Regelung neu lernen".
- **Diesel price sensor:** pick any price sensor (e.g. Tankerkoenig) in the options.
- **Diesel price:** action `airrex.preis_setzen` (e.g. from a Tankerkoenig sensor via
  automation) and sensor "Dieselpreis". Refuels without their own price use it.
- Refuel log: entries within 15 minutes are merged into one refuel (e.g. 20 l + 5 l from two
  buttons), also while the burner runs.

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
