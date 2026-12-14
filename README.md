# Airrex-HA: Airrex (REXNORDIC) heaters in Home Assistant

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
| Fuel consumption | current l/h and total litres, estimated from the manufacturer figures while the flame is on (AH-500i 1.05 / 1.42 l/h, AH-900i 1.81 / 2.3 l/h, adjustable in the options). Once the refuel log has enough data, the measured consumption is used instead. The total sensor works in the energy dashboard |
| Refuel log | action `airrex.tanken` (litres, default 20, optional price per litre, "filled up"). Sensors: diesel in tank (l), range (h), burner hours, refuelled total, fuel cost, measured consumption (l/h). Partial fills work, see below |
| Switch "Sparbetrieb" (economy) | keeps the heater's target only 2 °C above its room reading and raises it step by step, so the heater picks LO instead of HI |
| External thermostat | optional temperature sensor in the options. Home Assistant then heats until that sensor reaches the comfort temperature |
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
- LO/HI: in thermostat mode the heater picks LO or HI by itself, depending on how far the room
  is below the target. A cold room with a high target therefore runs on HI for a long time.
  Use the "Sparbetrieb" switch to avoid that. The "Leistungsstufe" sensor shows the setting for
  manual mode, not necessarily the live stage in thermostat mode. Selecting LO/HI from Home
  Assistant is not confirmed yet.

## Refuel log

Log every refuel with the action `airrex.tanken`, e.g. as a dashboard button:

```yaml
action: airrex.tanken
data:
  liter: 20            # full 20 l can, use 10 for half a can
  preis_pro_liter: 1.79 # optional
  voll: false           # true if the tank is full afterwards
```

The measured consumption is the litres refuelled after the first logged refuel divided by the
burner hours between the first and the latest refuel. With regular partial refuels the value
gets better over time, between two "filled up" refuels it is exact. It is shown after 2 burner
hours and then replaces the manufacturer figures in all estimates. Correct the tank content
with `airrex.tankinhalt_setzen` if needed. Tank size is set in the options (AH-500i 45 l, AH-900i 70 l).

## External thermostat and economy mode

The heater can only be given a target temperature, it measures the room itself at the unit.
With an external sensor (options), Home Assistant decides when to heat: heat demand when the
sensor is the switching gap (default 0.5 °C) below the comfort temperature, no demand once it
is reached. While there is demand, the heater's target is set just above its own room reading:
2 °C with "Sparbetrieb" on (LO), 6 °C without (HI). Without demand it goes to the standby
temperature. If the sensor becomes unavailable, the heater regulates to the comfort
temperature by itself. The climate entity then shows the external temperature and the comfort
temperature, the heater's own values are in the attributes.

The external thermostat learns from every heating cycle (similar to Better Thermostat's time
based calibration, but simple and transparent): how far the temperature still rises after
stopping and how far it still falls after starting. It then stops and starts earlier by these
amounts (at most 1.5 °C). A minimum run time of 10 minutes and a minimum pause of 5 minutes
prevent short cycling, unless the room is more than 1 °C off. The learned values are shown as
diagnostic sensors and can be reset with `airrex.regelung_zuruecksetzen`.

### Preheat and insulation

Set "Warm um" (or call `airrex.vorheizen`) and the heater starts early enough to reach the
comfort temperature by then. The integration learns a simple room model from your data, using
the outdoor temperature (weather entity or sensor, selectable in the options):

- **Auskühlzeit** (cool-down time constant, hours): how well the room keeps its heat. After this
  time without heating, about 63 % of the gap to the outdoor temperature is gone.
- **Heizleistung** (K/h): how fast the heater would warm the room without losses.

The preheat time follows from both, and gets more accurate with every heating and cool-down
phase. Remote start only works while the heater is switched on in standby.

### CO shutdown

Pick your CO detector in the options (section Safety). When it alarms, the heater is switched
off right away, even if remote off is otherwise blocked, heating stays locked until the alarm is
over, and you get a notification plus the event `airrex_co_alarm` for your own automations.
This is an extra layer only: always keep a standalone CO alarm (EN 50291) with its own siren.

### Diesel price

Easiest: pick a price sensor (e.g. from the Tankerkoenig integration) in the options. Or:
`airrex.preis_setzen` stores the current price per litre, refuels without their own price use
it. Example automation with the core Tankerkoenig integration:

```yaml
triggers:
  - trigger: state
    entity_id: sensor.my_station_diesel
actions:
  - action: airrex.preis_setzen
    data:
      preis_pro_liter: "{{ states('sensor.my_station_diesel') | float }}"
```

Without an external sensor, "Sparbetrieb" raises the target in 2 °C steps above the room
reading up to the comfort temperature.

## Installation

### HACS

1. HACS > ⋮ > Custom repositories > add `https://github.com/ottool/ha-airrex`, type *Integration*.
2. Install **Airrex-HA** and restart Home Assistant.

### Manual

Copy `custom_components/airrex` to `/config/custom_components/airrex` and restart Home Assistant.

### Setup

Settings > Devices & services > Add integration > **Airrex-HA**,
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
- **LO/HI:** Im Thermostatbetrieb wählt das Gerät die Stufe selbst nach dem Abstand zwischen
  Raum und Soll. Kalte Halle plus 18 °C Wohlfühltemperatur heißt lange HI. Abhilfe: Schalter
  **Sparbetrieb**. Dann setzt Home Assistant das Gerätesoll nur 2 °C über die Raumtemperatur am
  Gerät und zieht es schrittweise nach, das Gerät bleibt auf LO.
- **Tankbuch:** Aktion `airrex.tanken` mit Litern (Standard 20, halber Kanister 10), optional
  Preis pro Liter und "voll getankt". Daraus: Diesel im Tank, Reichweite, Brennstunden, Kosten
  und **echter Verbrauch** (getankte Liter nach dem ersten Eintrag geteilt durch die Brennstunden
  bis zum letzten Eintrag). Teilbetankungen funktionieren, der Wert wird mit jedem Tanken genauer.
  Sobald er da ist (ab 2 Brennstunden), ersetzt er die Herstellerangaben.
- **Externer Thermostat:** In den Optionen einen Temperaturfühler wählen. Dann heizt die Anlage,
  bis der Fühler die Wohlfühltemperatur erreicht (Start bei Wohlfühltemperatur minus
  Schaltabstand, Standard 0,5 °C). Fällt der Fühler aus, regelt das Gerät selbst.
- **Lernende Regelung:** Mit externem Fühler lernt die Integration pro Heizzyklus, wie weit es
  nach dem Abschalten nachheizt und nach dem Einschalten noch abkühlt, und schaltet entsprechend
  früher. Mindestlaufzeit 10 Minuten, Mindestpause 5 Minuten gegen häufiges Takten.
- **Dieselpreis:** `airrex.preis_setzen`, z. B. per Automation aus der Tankerkönig-Integration.
  Tankvorgänge ohne Preis bekommen diesen Preis. Mehrere Tank-Einträge innerhalb von
  15 Minuten zählen als ein Tankvorgang.
- **CO-Abschaltung:** CO-Melder in den Optionen wählen. Bei Alarm schaltet die Heizung sofort
  aus (auch wenn Ausschalten sonst gesperrt ist) und Heizen bleibt gesperrt. Ersetzt keinen
  eigenständigen CO-Melder mit eigener Sirene.
- **Alles an einem Ort:** Die Optionen sind in Abschnitte gegliedert (Tank und Preis,
  Thermostat und Lernen, Sicherheit). Dieselpreis kann direkt ein Tankerkönig-Sensor sein.
- **Vorheizen:** „Warm um“ setzen, die Heizung startet rechtzeitig. Dafür lernt die
  Integration aus Raum- und Außentemperatur, wie schnell die Halle auskühlt (Sensor
  „Auskühlzeit“, ein Maß für die Dämmung) und wie schnell die Heizung sie aufheizt.
- **Regelart „Manuell LO“:** Seit Steuerungsfirmware 16 fährt die Airrex im Automatikbetrieb
  nur noch HI. In dieser Regelart läuft sie bei Wärmebedarf im manuellen Betrieb auf LO und geht
  sonst auf Thermostat mit Bereitschaftstemperatur. Fernstart bleibt dabei erhalten.
- **Aufheizen auf HI, Halten auf LO:** In der Regelart „Manuell LO“ heizt die Airrex auf HI bis
  zum Ziel, läuft dann auf LO weiter und schaltet erst 0,5 °C darüber ab (einstellbar). Hält LO
  die Temperatur nicht, geht sie wieder auf HI. Mit dem Schalter **Sparbetrieb** läuft sie
  leise immer auf LO.
- **Installation:** HACS > Benutzerdefinierte Repositories > `https://github.com/ottool/ha-airrex`,
  Typ Integration. Danach unter Geräte & Dienste "Airrex-HA" hinzufügen und mit dem
  Konto aus der App anmelden.
