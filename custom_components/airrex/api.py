"""Client für die Airrex/REXNORDIC-Cloud (HTTP-Login und MQTT).

Dieses Modul hängt nicht von Home Assistant ab, damit es sich einzeln testen lässt.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import aiohttp
import paho.mqtt.client as mqtt

from .const import (
    DEFAULT_ADDRESS,
    DEVICE_API,
    ERROR_TEXTS,
    FUEL_PERCENT,
    K_BURNING_SENSOR,
    K_CONFIG_TEMP,
    K_CURRENT_TEMP,
    K_ERROR,
    K_FAN_LEVEL,
    K_FUEL_LEVEL,
    K_INPUT_VOLTAGE,
    K_IOT_VERSION,
    K_LOCK,
    K_MCU_VERSION,
    K_MODE,
    K_MODEL_NAME,
    K_OFF_TIMER,
    K_OIL_PUMP,
    K_POWER,
    K_RPM,
    K_RUNNING_CURRENT,
    K_TEMP_TYPE,
    K_TOTAL_RUNNING,
    K_WIFI_RSSI,
    LNOX_MODEL_NAME,
    LNOX_OFFSET,
    MQTT_HOST,
    MQTT_PORT,
    REQ_COMMAND,
    REQ_GET_STATE,
    TOPIC_APP,
    TOPIC_DEVICE,
    TOPIC_STATE,
    USER_API,
)

_LOGGER = logging.getLogger(__name__)

CA_FILE = Path(__file__).parent / "airrex_ca.crt"

# Reihenfolge, in der TLS-Varianten probiert werden. Die App selbst prüft
# Zertifikate gar nicht, deshalb kann "insecure" nötig sein.
SSL_MODES = ("strict", "chain", "insecure")

# Felder, die nie im Log landen dürfen
REDACT_KEYS = {
    "utk", "apw", "ptp", "uid", "ue", "email", "pw", "loc", "wid", "serialno", "_id",
    "102", "broker_passwd", "passwd", "ssid",
}


def redact(obj: Any) -> Any:
    """Zugangsdaten und persönliche Daten für Logs schwärzen."""
    if isinstance(obj, dict):
        return {k: ("**REDACTED**" if str(k) in REDACT_KEYS else redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj


# Fehlercodes der Cloud, die auf falsche Zugangsdaten hindeuten
AUTH_ERROR_CODES = {-101, -102, -103, -105, -106, -107, -110}
RC_TEXTS = {
    -101: "Konto unbekannt",
    -102: "Falsches Passwort",
    -103: "Token ungültig",
    -105: "Nicht angemeldet",
    -106: "Token fehlt",
    -107: "E-Mail-Adresse noch nicht bestätigt",
    -110: "Konto gelöscht",
}


class AirrexError(Exception):
    """Allgemeiner Fehler."""


class AirrexAuthError(AirrexError):
    """Zugangsdaten abgelehnt."""


class AirrexConnectionError(AirrexError):
    """Server nicht erreichbar."""


def build_ssl_context(mode: str) -> ssl.SSLContext:
    """TLS-Kontext bauen. Blockiert (lädt Zertifikate), also im Executor aufrufen."""
    if mode == "insecure":
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    ctx = ssl.create_default_context()
    try:
        ctx.load_verify_locations(cafile=str(CA_FILE))
    except (OSError, ssl.SSLError) as err:  # pragma: no cover
        _LOGGER.debug("Airrex-CA konnte nicht geladen werden: %s", err)
    if mode == "chain":
        ctx.check_hostname = False
    return ctx


# --------------------------------------------------------------------------
# Datenmodelle
# --------------------------------------------------------------------------


@dataclass
class AirrexDevice:
    """Ein Gerät aus der Geräteliste."""

    mcu_id: str
    model_type: int
    model_name: str
    name: str
    wifi_mac: str | None = None
    serial: str | None = None
    server_id: str | None = None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> AirrexDevice:
        return cls(
            mcu_id=str(data["mid"]),
            model_type=int(data.get("dtype", 0)),
            model_name=str(data.get("dmn") or ""),
            name=str(data.get("dn") or data.get("dmn") or data["mid"]),
            wifi_mac=data.get("wid"),
            serial=data.get("serialno"),
            server_id=data.get("_id"),
        )

    @property
    def model(self) -> str | None:
        """AH-500i oder AH-900i aus der Seriennummer ableiten (wie in der App)."""
        from .const import AH500I_SERIAL_PREFIXES  # noqa: PLC0415

        serial = (self.serial or "").strip()
        if serial[:4] in AH500I_SERIAL_PREFIXES:
            return "AH-500i"
        if self.model_name.startswith("AH-"):
            return self.model_name
        return None

    def as_dict(self) -> dict[str, Any]:
        return {
            "mid": self.mcu_id,
            "dtype": self.model_type,
            "dmn": self.model_name,
            "dn": self.name,
            "wid": self.wifi_mac,
            "serialno": self.serial,
            "_id": self.server_id,
        }


def _to_int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _to_float(value: Any) -> float | None:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def normalize_state(raw: dict[str, Any]) -> dict[str, str]:
    """Kompakte Statusmeldung in lange Schlüssel umrechnen (wie element.C in der App)."""
    if "0" not in raw:
        return {str(k): str(v) for k, v in raw.items()}
    model = str(raw.get(K_MODEL_NAME, ""))
    if model and model != LNOX_MODEL_NAME:
        _LOGGER.debug("Unbekanntes Modell %s, werte als AH-500i/900i aus", model)
    offset = LNOX_OFFSET
    out: dict[str, str] = {}
    for key, value in raw.items():
        num = _to_int(key)
        if num is None:
            out[str(key)] = str(value)
        elif num >= 100:
            out[str(num)] = str(value)
        else:
            out[str(num + offset)] = str(value)
    return out


@dataclass
class HeaterState:
    """Zustand eines AH-500i/900i."""

    raw: dict[str, str] = field(default_factory=dict)
    timestamp: float = 0.0

    def _get(self, key: str) -> str | None:
        return self.raw.get(key)

    @property
    def power(self) -> bool | None:
        v = self._get(K_POWER)
        return None if v is None else v == "1"

    @property
    def mode(self) -> int | None:
        return _to_int(self._get(K_MODE))

    @property
    def current_temp(self) -> float | None:
        v = self._get(K_CURRENT_TEMP)
        if v is None or v.strip().upper() == "LO":
            return None
        return _to_float(v)

    @property
    def current_temp_low(self) -> bool:
        v = self._get(K_CURRENT_TEMP)
        return v is not None and v.strip().upper() == "LO"

    @property
    def config_temp(self) -> int | None:
        return _to_int(self._get(K_CONFIG_TEMP))

    @property
    def lock(self) -> bool | None:
        v = self._get(K_LOCK)
        return None if v is None else v == "1"

    @property
    def fuel_level(self) -> int | None:
        return _to_int(self._get(K_FUEL_LEVEL))

    @property
    def fuel_percent(self) -> int | None:
        lvl = self.fuel_level
        return FUEL_PERCENT.get(lvl) if lvl is not None else None

    @property
    def error_code(self) -> int | None:
        return _to_int(self._get(K_ERROR))

    @property
    def error_text(self) -> str | None:
        code = self.error_code
        if code is None:
            return None
        return ERROR_TEXTS.get(code, f"Unbekannter Fehler {code}")

    @property
    def burning(self) -> int | None:
        return _to_int(self._get(K_BURNING_SENSOR))

    @property
    def total_running(self) -> int | None:
        return _to_int(self._get(K_TOTAL_RUNNING))

    @property
    def input_voltage(self) -> float | None:
        return _to_float(self._get(K_INPUT_VOLTAGE))

    @property
    def running_current(self) -> float | None:
        return _to_float(self._get(K_RUNNING_CURRENT))

    @property
    def fahrenheit(self) -> bool:
        return (self._get(K_TEMP_TYPE) or "C").upper() == "F"

    @property
    def mcu_version(self) -> str | None:
        return self._get(K_MCU_VERSION)

    @property
    def iot_version(self) -> str | None:
        return self._get(K_IOT_VERSION)

    @property
    def rpm(self) -> float | None:
        return _to_float(self._get(K_RPM))

    @property
    def oil_pump(self) -> int | None:
        return _to_int(self._get(K_OIL_PUMP))

    @property
    def fan_level(self) -> int | None:
        return _to_int(self._get(K_FAN_LEVEL))

    @property
    def off_timer(self) -> int | None:
        return _to_int(self._get(K_OFF_TIMER))

    @property
    def wifi_rssi(self) -> int | None:
        return _to_int(self._get(K_WIFI_RSSI))


# --------------------------------------------------------------------------
# Befehle
# --------------------------------------------------------------------------


def build_command(command: str, value: str | int, address: str = DEFAULT_ADDRESS) -> str:
    return json.dumps(
        {
            "app_req_type": REQ_COMMAND,
            "request": {"address": address, "command": command, "value": str(value)},
        },
        separators=(",", ":"),
    )


def build_get_state(address: str = DEFAULT_ADDRESS) -> str:
    return json.dumps(
        {"app_req_type": REQ_GET_STATE, "request": {"address": address}},
        separators=(",", ":"),
    )


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------


class AirrexCloud:
    """Login und Geräteliste über die HTTPS-API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str,
        password: str,
        ssl_mode: str | None = None,
        user_api: str = USER_API,
        device_api: str = DEVICE_API,
    ) -> None:
        self._session = session
        self.email = email
        self._password = password
        self.ssl_mode = ssl_mode
        self._user_api = user_api
        self._device_api = device_api
        self._contexts: dict[str, ssl.SSLContext] = {}
        self.token: str | None = None
        self.mqtt_password: str | None = None
        self.user_id: str | None = None

    async def _ctx(self, mode: str) -> ssl.SSLContext:
        if mode not in self._contexts:
            loop = asyncio.get_running_loop()
            self._contexts[mode] = await loop.run_in_executor(None, build_ssl_context, mode)
        return self._contexts[mode]

    async def _post(self, url: str, body: dict[str, Any], token: str | None = None) -> dict[str, Any]:
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if token:
            headers["Authorization"] = token
        modes = (self.ssl_mode,) if self.ssl_mode else SSL_MODES
        last_err: Exception | None = None
        for mode in modes:
            try:
                ctx = await self._ctx(mode)
                async with self._session.post(
                    url,
                    data=json.dumps(body),
                    headers=headers,
                    ssl=ctx,
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as resp:
                    text = await resp.text()
                    if mode != self.ssl_mode:
                        if mode == "insecure":
                            _LOGGER.warning(
                                "Airrex-Server: Zertifikat konnte nicht geprüft werden, "
                                "Verbindung läuft verschlüsselt, aber ohne Zertifikatsprüfung"
                            )
                        self.ssl_mode = mode
                    try:
                        data = json.loads(text)
                    except ValueError as err:
                        _LOGGER.debug("POST %s -> %s (kein JSON)", url, resp.status)
                        raise AirrexConnectionError(
                            f"Ungültige Antwort vom Server (HTTP {resp.status})"
                        ) from err
                    _LOGGER.debug("POST %s -> %s %s", url, resp.status, redact(data))
                    return data
            except (aiohttp.ClientSSLError, ssl.SSLError) as err:
                _LOGGER.debug("TLS-Modus %s fehlgeschlagen: %s", mode, err)
                last_err = err
                continue
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                raise AirrexConnectionError(f"Server nicht erreichbar: {err}") from err
        raise AirrexConnectionError(f"TLS-Verbindung fehlgeschlagen: {last_err}")

    @staticmethod
    def _check_rc(data: dict[str, Any], auth: bool = False) -> None:
        rc = _to_int(data.get("rc"))
        if rc is None:
            raise AirrexConnectionError(f"Antwort ohne Ergebniscode: {redact(data)}")
        if rc >= 0:
            return
        text = RC_TEXTS.get(rc, f"Fehlercode {rc}")
        if auth or rc in AUTH_ERROR_CODES:
            raise AirrexAuthError(text)
        raise AirrexError(text)

    async def login(self) -> None:
        data = await self._post(
            f"{self._user_api}/login/loginV2", {"email": self.email, "pw": self._password}
        )
        self._check_rc(data, auth=True)
        result = data.get("result") or {}
        self.token = result.get("utk")
        self.mqtt_password = result.get("apw")
        self.user_id = result.get("uid")
        if not self.token or not self.mqtt_password:
            raise AirrexConnectionError("Login-Antwort unvollständig")

    async def get_devices(self) -> list[AirrexDevice]:
        if not self.token:
            await self.login()
        devices: list[AirrexDevice] = []
        index = 0
        while True:
            data = await self._post(
                f"{self._device_api}/device/lists",
                {"index": index, "read_count": 20},
                token=self.token,
            )
            self._check_rc(data)
            items = data.get("result") or []
            for item in items:
                try:
                    devices.append(AirrexDevice.from_api(item))
                except (KeyError, TypeError, ValueError) as err:
                    _LOGGER.warning("Gerät konnte nicht gelesen werden: %s (%s)", redact(item), err)
            total = _to_int(data.get("total_count")) or len(devices)
            index += len(items)
            if not items or index >= total:
                break
        return devices


# --------------------------------------------------------------------------
# MQTT
# --------------------------------------------------------------------------


def _client_id() -> str:
    return "paho" + str(time.time_ns() + random.randint(0, 999999))


class AirrexMqtt:
    """MQTT-Verbindung zur Cloud. Läuft in einem eigenen Thread (paho)."""

    def __init__(
        self,
        email: str,
        password: str,
        mcu_ids: list[str],
        on_message: Callable[[str, str, dict[str, Any]], None],
        on_connection: Callable[[bool], None] | None = None,
        on_auth_failed: Callable[[], None] | None = None,
        ssl_mode: str | None = None,
        host: str = MQTT_HOST,
        port: int = MQTT_PORT,
        use_tls: bool = True,
    ) -> None:
        self._email = email
        self._password = password
        self._mcu_ids = list(mcu_ids)
        self._on_message_cb = on_message
        self._on_connection_cb = on_connection
        self._on_auth_failed_cb = on_auth_failed
        self.ssl_mode = ssl_mode
        self._host = host
        self._port = port
        self._use_tls = use_tls
        self._client: mqtt.Client | None = None
        self._connected = threading.Event()
        self._connect_rc: Any = None
        self._stopping = False
        self.connected = False

    # -- Lebenszyklus (blockierend, im Executor aufrufen) -------------------

    def _make_client(self, mode: str | None) -> mqtt.Client:
        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=_client_id(),
            protocol=mqtt.MQTTv311,
        )
        client.username_pw_set(self._email, self._password)
        if self._use_tls and mode:
            ctx = build_ssl_context(mode)
            client.tls_set_context(ctx)
            if mode != "strict":
                client.tls_insecure_set(True)
        client.reconnect_delay_set(min_delay=5, max_delay=300)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        return client

    def connect(self, timeout: float = 20) -> None:
        modes: tuple[str | None, ...]
        if not self._use_tls:
            modes = (None,)
        elif self.ssl_mode:
            modes = (self.ssl_mode,)
        else:
            modes = SSL_MODES
        last_err: Exception | None = None
        for mode in modes:
            client = self._make_client(mode)
            self._connected.clear()
            self._connect_rc = None
            try:
                client.connect(self._host, self._port, keepalive=60)
            except ssl.SSLError as err:
                _LOGGER.debug("MQTT TLS-Modus %s fehlgeschlagen: %s", mode, err)
                last_err = err
                continue
            except OSError as err:
                raise AirrexConnectionError(f"MQTT nicht erreichbar: {err}") from err
            client.loop_start()
            if not self._connected.wait(timeout):
                client.loop_stop()
                client.disconnect()
                raise AirrexConnectionError("MQTT: keine Antwort vom Broker")
            rc = self._connect_rc
            if rc is not None and getattr(rc, "is_failure", False):
                client.loop_stop()
                client.disconnect()
                if getattr(rc, "value", None) in (4, 5, 134, 135):
                    raise AirrexAuthError(f"MQTT-Anmeldung abgelehnt: {rc}")
                raise AirrexConnectionError(f"MQTT-Verbindung abgelehnt: {rc}")
            if mode == "insecure" and self.ssl_mode != "insecure":
                _LOGGER.warning(
                    "Airrex-MQTT: Zertifikat konnte nicht geprüft werden, "
                    "Verbindung läuft verschlüsselt, aber ohne Zertifikatsprüfung"
                )
            self.ssl_mode = mode
            self._client = client
            return
        raise AirrexConnectionError(f"MQTT TLS-Verbindung fehlgeschlagen: {last_err}")

    def disconnect(self) -> None:
        self._stopping = True
        client, self._client = self._client, None
        if client is not None:
            try:
                client.disconnect()
            finally:
                client.loop_stop()
        self.connected = False

    def set_password(self, password: str) -> None:
        self._password = password
        if self._client is not None:
            self._client.username_pw_set(self._email, password)

    # -- Senden -------------------------------------------------------------

    def publish(self, mcu_id: str, payload: str) -> None:
        if self._client is None or not self.connected:
            raise AirrexConnectionError("MQTT nicht verbunden")
        topic = TOPIC_APP.format(mcu_id=mcu_id)
        _LOGGER.debug("MQTT -> %s %s", topic, payload)
        info = self._client.publish(topic, payload, qos=1)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise AirrexConnectionError(f"Senden fehlgeschlagen ({info.rc})")

    def request_state(self, mcu_id: str) -> None:
        self.publish(mcu_id, build_get_state())

    def send_command(self, mcu_id: str, command: str, value: str | int) -> None:
        self.publish(mcu_id, build_command(command, value))

    # -- Callbacks (paho-Thread) --------------------------------------------

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        self._connect_rc = reason_code
        failed = getattr(reason_code, "is_failure", False)
        _LOGGER.debug("MQTT verbunden: %s", reason_code)
        if not failed:
            for mcu_id in self._mcu_ids:
                client.subscribe(TOPIC_DEVICE.format(mcu_id=mcu_id), qos=1)
                client.subscribe(TOPIC_STATE.format(mcu_id=mcu_id), qos=1)
            self.connected = True
            if self._on_connection_cb:
                self._on_connection_cb(True)
        else:
            self.connected = False
            if getattr(reason_code, "value", None) in (4, 5, 134, 135) and self._client is not None:
                if self._on_auth_failed_cb:
                    self._on_auth_failed_cb()
        self._connected.set()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:
        was = self.connected
        self.connected = False
        if not self._stopping:
            _LOGGER.debug("MQTT getrennt: %s", reason_code)
        if was and self._on_connection_cb:
            self._on_connection_cb(False)

    def _on_message(self, client, userdata, msg) -> None:
        topic = msg.topic
        try:
            payload = json.loads(msg.payload.decode("utf-8", errors="replace"))
        except ValueError:
            _LOGGER.debug("MQTT <- %s (kein JSON): %r", topic, msg.payload[:200])
            return
        _LOGGER.debug("MQTT <- %s %s", topic, redact(payload))
        if not isinstance(payload, dict):
            return
        mcu_id = topic.rsplit("/", 1)[-1]
        kind = "state" if topic.startswith("hebsiba/device/state/") else "response"
        try:
            self._on_message_cb(mcu_id, kind, payload)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Fehler beim Verarbeiten einer MQTT-Nachricht")
