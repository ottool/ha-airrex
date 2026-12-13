# Airrex AH-500i: Cloud-Protokoll (REXNORDIC-App 3.3.7)

Quelle: Analyse der Android-App `com.rexnordic.airrexiot` 3.3.7 und Tests an einer AH-500i.
Plattform des Herstellers: Incowiz (Korea), interner Projektname "hebsiba".
Mit dieser Integration live getestet (Dezember 2026): Login, Status und Steuerung funktionieren aus der Ferne, mit gültigem TLS-Zertifikat.

## Server

| Zweck | Adresse |
|---|---|
| User-API (Login) | `https://airrexiot.rexnordic.com:4100/api/v1` |
| Geräte-API | `https://airrexiot.rexnordic.com:4102/api/v1` |
| Monitoring-API | `https://airrexiot.rexnordic.com:4104/api/v1` |
| MQTT (TLS) | `airrexiot.rexnordic.com:8883` |

## Login

`POST /login/loginV2` auf Port 4100, JSON:

```json
{"email": "...", "pw": "..."}
```

Antwort: `rc` (Ergebniscode, `>= 0` = Erfolg), `result` mit
`uid`, `utk` (Token für `Authorization`-Header, ohne "Bearer"), `apw` (MQTT-Passwort), `ptp` (Push-Topic), `ev` (E-Mail bestätigt).

Fehlercodes: `-101` Konto unbekannt, `-102` falsches Passwort, `-103` Token ungültig, `-107` E-Mail nicht bestätigt, `-110` Konto gelöscht.

## Geräteliste

`POST /device/lists` auf Port 4102, Header `Authorization: <utk>`, Body `{"index":0,"read_count":20}`.
Pro Gerät: `_id`, `dtype` (208 = AH-500i/900i "Heater LNOX"), `dmn` (Modell), `mid` (MCU-ID), `wid` (WLAN-MAC), `dn` (Name), `serialno`.

## MQTT

- Login: Benutzer = E-Mail, Passwort = `apw`, QoS 1, Keepalive 60 s
- Senden: `hebsiba/app/<mcuId>`
- Empfangen: `hebsiba/device/<mcuId>` (Antworten), `hebsiba/device/state/<mcuId>` (Status)
- App und Integration können gleichzeitig verbunden sein (getestet).

### Befehle

Grundform, alle Werte als Strings, `address` ist standardmäßig `"01"`:

```json
{"app_req_type":1,"request":{"address":"01","command":"<cmd>","value":"<wert>"}}
```

| Funktion | command | value |
|---|---|---|
| Ein/Aus | `1` | `1` an, `0` aus (an: siehe unten) |
| Modus | `2` | `0` Thermostat, `1` Zeit (manuell) |
| Temperatur hoch | `3` | `1` |
| Temperatur runter | `4` | `1` |
| Abschalttimer | `5` | Minuten, `0` = aus |
| Tastensperre | `6` | `1` an, `0` aus |
| Leistung LO/HI (?) | `a` | `0` LO, `1` HI. Wird quittiert, Wirkung noch unklar |

Status abfragen: `{"app_req_type":9,"request":{"address":"01"}}`

Antwort auf Befehle (Topic `hebsiba/device/<mcuId>`):

```json
{"device_response_type":1,"response":{"result":"1","command":"3","value":"07","originate":"1","address":"01"}}
```

Bei Temperatur hoch/runter steht in `value` die neue Solltemperatur.

- Solltemperatur gibt es nur schrittweise (hoch/runter), kein direktes Setzen.
- Solltemperatur und Modus lassen sich auch im Aus-Zustand ändern (getestet).

**Einschalten aus der Ferne ist gesperrt.** Die App zeigt bei ausgeschaltetem Gerät nur einen Hinweis (`label_power_off_only`). Die Gerätefirmware quittiert `command 1 / value 1` mit `result 1`, der Status bleibt aber auf Aus (getestet). Ausschalten aus der Ferne geht.

Möglicher Umweg: Gerät am Taster im Thermostat-Modus mit niedriger Solltemperatur einschalten (Bereitschaft). Laut Handbuch zündet es, wenn der Raum 2 °C unter Soll liegt, und stoppt bei 1 °C über Soll. Fernstart dann durch Hochsetzen der Solltemperatur (noch nicht bestätigt).

### Status (Heater LNOX, Typ 208)

Kompakte Form: Wenn die Nachricht einen Schlüssel `"0"` enthält, werden Schlüssel unter 100 um 1000 erhöht (`"2"` wird `1002`).

| Schlüssel | Bedeutung |
|---|---|
| 1001 | Modellname (`ESMLNOX`) |
| 1002 | Power (`1`/`0`) |
| 1003 | Modus (0 Thermostat, 1 Zeit) |
| 1004 | Ist-Temperatur (String, zweistellig, kann `LO` sein) |
| 1005 | Solltemperatur |
| 1006 | Tastensperre |
| 1007 | Tankstand 0 bis 5 (×20 %), 9 = Sonderwert |
| 1008 | Fehlercode (Zuordnung siehe `const.py`) |
| 1009 | MCU-OTA-Status |
| 1010 | Flammsensor |
| 1011 | Gesamtlaufzeit (Einheit unklar) |
| 1012 | Eingangsspannung |
| 1013 | Stromaufnahme |
| 1014 | Einheit `C`/`F` |
| 1015 | MCU-Firmware |
| 1016 | Brennermotor-Drehzahl |
| 1017 | Leistungseinstellung LO/HI (1/2), auch im Aus-Zustand gesetzt |
| 1018 | unklar (in der App "Lüfterstufe") |
| 1019 | Abschalttimer |
| 100 / 101 / 102 / 103 / 104 / 105 / 106 | Adresse, Typkennung, WLAN-MAC, IoT-Version, Modellname, MCU-ID, WLAN-RSSI |

## Offene Punkte

- Bereitschaft im Thermostat-Modus als Fernstart bestätigen.
- Befehl für LO/HI klären.
- Zuordnung der Fehlercodes 1008 zu ER0 bis ER9 am echten Gerät prüfen.
- Einheit der Gesamtlaufzeit (1011).
