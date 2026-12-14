"""Konstanten für die Airrex-Integration."""

from __future__ import annotations

DOMAIN = "airrex"
MANUFACTURER = "Rex Nordic / Airrex"

CONF_VERIFY_SSL_MODE = "ssl_mode"

# Server (aus der REXNORDIC-App 3.3.7)
API_HOST = "airrexiot.rexnordic.com"
USER_API = f"https://{API_HOST}:4100/api/v1"
DEVICE_API = f"https://{API_HOST}:4102/api/v1"
MQTT_HOST = API_HOST
MQTT_PORT = 8883

TOPIC_APP = "hebsiba/app/{mcu_id}"
TOPIC_DEVICE = "hebsiba/device/{mcu_id}"
TOPIC_STATE = "hebsiba/device/state/{mcu_id}"

DEFAULT_ADDRESS = "01"

# Gerätetypen
MODEL_TYPE_HEATER_F = 205
MODEL_TYPE_HEATER_LNOX = 208
SUPPORTED_MODEL_TYPES = {MODEL_TYPE_HEATER_LNOX}

# Befehle (command)
CMD_POWER = "1"
CMD_MODE = "2"
CMD_TEMP_UP = "3"
CMD_TEMP_DOWN = "4"
CMD_OFF_TIMER = "5"
CMD_LOCK = "6"
CMD_FAN_LEVEL = "a"

# app_req_type
REQ_COMMAND = 1
REQ_GET_STATE = 9

MODE_THERMOSTAT = 0
MODE_MANUAL = 1

# Statusschlüssel allgemein
K_ADDRESS = "100"
K_WIFI_MAC = "102"
K_IOT_VERSION = "103"
K_MODEL_NAME = "104"
K_MCU_ID = "105"
K_WIFI_RSSI = "106"

# Statusschlüssel Heater LNOX (AH-500i / AH-900i)
LNOX_OFFSET = 1000
K_POWER = "1002"
K_MODE = "1003"
K_CURRENT_TEMP = "1004"
K_CONFIG_TEMP = "1005"
K_LOCK = "1006"
K_FUEL_LEVEL = "1007"
K_ERROR = "1008"
K_MCU_OTA_STATE = "1009"
K_BURNING_SENSOR = "1010"
K_TOTAL_RUNNING = "1011"
K_INPUT_VOLTAGE = "1012"
K_RUNNING_CURRENT = "1013"
K_TEMP_TYPE = "1014"
K_MCU_VERSION = "1015"
K_RPM = "1016"
K_OIL_PUMP = "1017"
K_FAN_LEVEL = "1018"
K_OFF_TIMER = "1019"

LNOX_MODEL_NAME = "ESMLNOX"

# Fehlertexte, Zuordnung wie in der App (label_heater_f_error_N),
# Anzeige am Gerät in Klammern.
ERROR_TEXTS: dict[int, str] = {
    0: "Normal",
    1: "ER1 Flamme vor dem Zünden",
    2: "ER2 Temperaturfühler defekt",
    3: "ER3 Stoß oder Kippen",
    4: "ER4 Überhitzungsschutz",
    5: "ER5 Brennermotor ohne Strom",
    6: "ER6 Brennermotor Drehzahlfehler",
    7: "OIL Kraftstoffmangel",
    8: "ER0 Fehlzündung",
    9: "ER9 Vorheizfühler defekt",
    10: "ER8 Vorheizfehler",
}

FUEL_PERCENT = {0: 0, 1: 20, 2: 40, 3: 60, 4: 80, 5: 100}

POLL_INTERVAL_S = 60
STALE_AFTER_S = 330
MIN_TEMP = 0
MAX_TEMP = 40

# Optionen
OPT_ALLOW_REMOTE_OFF = "allow_remote_off"
OPT_RATE_LO = "fuel_rate_lo"
OPT_RATE_HI = "fuel_rate_hi"

# Herstellerangaben Kraftstoffverbrauch in l/h (LO, HI)
FUEL_RATES = {
    "AH-500i": (1.05, 1.42),
    "AH-900i": (1.81, 2.3),
}
DEFAULT_STANDBY_TEMP = 0
DEFAULT_COMFORT_TEMP = 18

# 1017: Leistungseinstellung
POWER_LO = 1
POWER_HI = 2

# Seriennummer-Präfixe aus der App (element/v.java)
AH500I_SERIAL_PREFIXES = ("1111", "19TN")

# Tankbuch
OPT_TANK_CAPACITY = "tank_capacity"
TANK_CAPACITY = {"AH-500i": 45.0, "AH-900i": 70.0}
DEFAULT_REFUEL_LITERS = 20.0
SERVICE_REFUEL = "tanken"
SERVICE_SET_TANK = "tankinhalt_setzen"
# Echter Verbrauch erst ab so vielen Brennstunden anzeigen
MIN_HOURS_REAL_RATE = 2.0

# Externer Thermostat
OPT_EXT_SENSOR = "external_sensor"
OPT_EXT_HYSTERESIS = "external_hysteresis"
OPT_EXT_BOOST = "external_boost"
DEFAULT_EXT_HYSTERESIS = 0.5
DEFAULT_EXT_BOOST = 2.0
# Abstand der Gerätesolltemperatur zur Geräteraumtemperatur.
# Das Gerät zündet bei 2 K unter Soll und wählt HI/LO selbst nach dem Abstand.
EXT_ECO_OFFSET = 2
EXT_BOOST_OFFSET = 6
# Mindestabstand zwischen zwei Nachführungen der Gerätesolltemperatur
EXT_MIN_INTERVAL_S = 120

SERVICE_SET_PRICE = "preis_setzen"
SERVICE_RESET_LEARNING = "regelung_zuruecksetzen"

# Lernende Regelung
OPT_LEARNING = "learning"
OPT_MIN_ON = "min_on_minutes"
OPT_MIN_OFF = "min_off_minutes"
DEFAULT_MIN_ON = 10
DEFAULT_MIN_OFF = 5

# CO-Abschaltung
OPT_CO_SENSOR = "co_sensor"
OPT_CO_THRESHOLD = "co_threshold"
DEFAULT_CO_THRESHOLD = 50  # ppm

# Dieselpreis aus einem beliebigen Sensor (z. B. Tankerkönig)
OPT_PRICE_SENSOR = "price_sensor"

# Außentemperatur und Vorheizen
OPT_OUTDOOR = "outdoor_source"
DEFAULT_OUTDOOR = "weather.forecast_home"
SERVICE_PREHEAT = "vorheizen"
SERVICE_PREHEAT_CANCEL = "vorheizen_abbrechen"
PREHEAT_SAFETY = 1.15  # 15 % Puffer auf die berechnete Vorheizzeit
PREHEAT_EXTRA_MIN = 5

# Regelart
OPT_CONTROL = "control_mode"
CONTROL_THERMOSTAT = "thermostat"  # Gerätesoll nachführen, Gerät wählt LO/HI selbst
CONTROL_MANUAL_LO = "manual_lo"  # Bedarf: manuell auf LO, kein Bedarf: Thermostat 0 °C
# Laufende Stufe an der Brennerdrehzahl erkennen (gemessen AH-500i: LO ~3200, HI ~3700)
RPM_LO_HI_LIMIT = 3450

# Aufheizen auf HI: liegt es beim Start mehr als so viele Kelvin unter dem Ziel,
# heizt die Airrex auf HI bis zum Ziel, danach LO
OPT_BOOST_K = "boost_kelvin"
DEFAULT_BOOST_K = 1.0
# Am Ziel weiter auf LO laufen bis Ziel + so viele Kelvin, dann aus
OPT_HOLD_ABOVE = "hold_above"
DEFAULT_HOLD_ABOVE = 0.5
# Nach dem Zünden ignoriert Firmware 16 LO für 2 bis 3 Minuten
LO_AFTER_IGNITION_S = 240
