# Airrex (REXNORDIC) for Home Assistant

Unofficial Home Assistant integration for Wi-Fi enabled **Airrex AH-500i** and **AH-900i**
diesel infrared heaters. It uses the same cloud as the official REXNORDIC app
(HTTPS login, control via MQTT), so the app keeps working alongside it.

> **Not affiliated with Rex Nordic Oy or Airrex.** Use at your own risk.

[Deutsch weiter unten](#deutsch)

## Safety

These heaters burn diesel with an open flame. If you automate or control one remotely,
install a carbon monoxide (CO) detector in the room and make sure there is enough ventilation.
The heater's own safety cut-offs (tilt, overheating, flame monitoring) stay active.

## Status

| Model | Status |
|---|---|
| AH-500i | tested |
| AH-900i | should work (same protocol), untested |
| Other Airrex models (heat pumps, models without Wi-Fi) | not supported |

## Features

| Entity | What it does |
|---|---|
| Climate | target temperature 0 to 40 °C, preset thermostat/manual, LO/HI |
| Switch "Heizen" (heating) | pauses heating without turning the heater off: sets the target to a standby temperature (default 0 °C, the lowest the heater accepts) and back to a comfort temperature (default 18 °C), both adjustable. The heater stays on, so it can be restarted remotely |
| Fuel consumption | current l/h and total litres, estimated from the manufacturer figures while the flame is on (AH-500i 1.05 / 1.42 l/h, AH-900i 1.81 / 2.3 l/h, adjustable in the options). The total sensor works in the energy dashboard |
| Binary sensor "Fernstart möglich" | on while the heater is switched on, i.e. it can be started remotely via the target temperature |
| Sensors | room temperature, target temperature, fuel level (20 % steps), error (ER0 to ER9, OIL) |
| Binary sensors | flame, problem, fuel low, online |
| Switch | key lock |
| Number | off timer (minutes, 0 = off) |
| Diagnostics | voltage, current, burner RPM, running time, Wi-Fi RSSI, firmware |

## Known limitations

- **Turning off remotely is blocked by default** (also the off timer), because the heater cannot
  be turned on again remotely. Use the "Heizen" switch instead, or allow it in the integration
  options. If the heater gets switched off anyway, Home Assistant shows a notification.
- **Remote start is blocked by the heater firmware.** The heater acknowledges the "on" command
  but stays off (the official app does not allow it either). Turning it **off** remotely works.
  Workaround being tested: switch the heater on at the device in thermostat mode with a low
  target temperature (standby) and raise the target remotely. The heater ignites when the room
  is 2 °C below target.
- The target temperature can only be stepped up or down by 1 °C, so larger changes take a few seconds.
- Cloud only, no local control.
- LO/HI switching is not confirmed yet.

## Installation

### HACS

1. HACS > ⋮ > Custom repositories > add `https://github.com/ottool/ha-airrex`, type *Integration*.
2. Install **Airrex (REXNORDIC)** and restart Home Assistant.

### Manual

Copy `custom_components/airrex` to `/config/custom_components/airrex` and restart Home Assistant.

### Setup

Settings > Devices & services > Add integration > **Airrex (REXNORDIC)**,
then sign in with your REXNORDIC app account. All supported heaters in the account are added.

## Troubleshooting

Enable debug logging on the integration page, reproduce the problem, disable debug logging and
attach the downloaded log to an issue. "Download diagnostics" on the device page adds the last
raw status message (personal data redacted).

## Protocol

See [`airrex-protokoll.md`](airrex-protokoll.md) (German) for the cloud API and MQTT messages.

## License

MIT

---

## Deutsch

Inoffizielle Integration für Airrex AH-500i/AH-900i mit WLAN über die REXNORDIC-Cloud.
Die App funktioniert parallel weiter.

- **Sicherheit:** Offene Flamme. Ein CO-Melder im Raum ist Pflicht, für ausreichend Lüftung sorgen.
- **Fernstart geht nicht.** Die Gerätefirmware ignoriert "Ein" aus der Ferne. Deshalb ist auch
  das Ausschalten aus Home Assistant standardmäßig gesperrt (in den Optionen freischaltbar).
  Stattdessen gibt es den Schalter **Heizen**: Aus setzt die Solltemperatur auf die
  Bereitschaftstemperatur (Standard 0 °C, weniger geht am Gerät nicht), An auf die Wohlfühltemperatur (Standard 18 °C).
  Die Heizung bleibt dabei eingeschaltet und lässt sich jederzeit aus der Ferne wieder starten.
- **Dieselverbrauch:** geschätzt aus den Herstellerangaben (AH-500i 1,05 / 1,42 l/h), nur solange
  die Flamme brennt. Der Gesamtzähler in Litern lässt sich im Energie-Dashboard verwenden.
- **Installation:** HACS > Benutzerdefinierte Repositories > `https://github.com/ottool/ha-airrex`,
  Typ Integration. Danach unter Geräte & Dienste "Airrex (REXNORDIC)" hinzufügen und mit dem
  Konto aus der App anmelden.
