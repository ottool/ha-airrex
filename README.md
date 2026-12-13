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
| Climate | off, target temperature 0 to 40 °C, preset thermostat/manual, LO/HI |
| Sensors | room temperature, target temperature, fuel level (20 % steps), error (ER0 to ER9, OIL) |
| Binary sensors | flame, problem, fuel low, online |
| Switch | key lock |
| Number | off timer (minutes, 0 = off) |
| Diagnostics | voltage, current, burner RPM, running time, Wi-Fi RSSI, firmware |

## Known limitations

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
- **Fernstart geht nicht.** Die Gerätefirmware ignoriert "Ein" aus der Ferne, Ausschalten geht.
  Umweg: am Gerät im Thermostat-Modus mit niedriger Solltemperatur einschalten (Bereitschaft)
  und die Solltemperatur aus der Ferne hochsetzen.
- **Installation:** HACS > Benutzerdefinierte Repositories > `https://github.com/ottool/ha-airrex`,
  Typ Integration. Danach unter Geräte & Dienste "Airrex (REXNORDIC)" hinzufügen und mit dem
  Konto aus der App anmelden.
