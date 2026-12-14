import asyncio, functools
from unittest.mock import patch
import pytest
from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.airrex.const import DOMAIN, USER_API, DEVICE_API
from custom_components.airrex import coordinator as coord_mod
from custom_components.airrex.api import AirrexMqtt

LOGIN_OK = {"rc": 0, "result": {"uid": "u1", "utk": "TOKEN", "apw": "MQTTPW", "ptp": "p", "ev": 1}}
DEVICES = {"rc": 0, "start_index": 0, "total_count": 1, "result": [
    {"_id": "x", "dtype": 208, "dmn": "AH-500i", "mid": "MCU123", "wid": "AA:BB:CC:DD:EE:FF", "dn": "Halle", "ue": "a@b.c", "serialno": "19TN0001"}]}

def mock_cloud(aioclient_mock, login=LOGIN_OK):
    aioclient_mock.post(f"{USER_API}/login/loginV2", json=login)
    aioclient_mock.post(f"{DEVICE_API}/device/lists", json=DEVICES)

async def test_flow_ok(hass, aioclient_mock):
    mock_cloud(aioclient_mock)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] is FlowResultType.FORM
    with patch("custom_components.airrex.async_setup_entry", return_value=True):
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_EMAIL: "A@b.c", CONF_PASSWORD: "geheim"})
    assert r["type"] is FlowResultType.CREATE_ENTRY, r
    assert r["data"][CONF_EMAIL] == "A@b.c"
    assert r["result"].unique_id == "a@b.c"

async def test_flow_bad_auth(hass, aioclient_mock):
    mock_cloud(aioclient_mock, login={"rc": -102})
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_EMAIL: "a@b.c", CONF_PASSWORD: "x"})
    assert r["type"] is FlowResultType.FORM and r["errors"] == {"base": "invalid_auth"}

@pytest.mark.enable_socket
@pytest.mark.allow_hosts(["127.0.0.1"])
async def test_full_setup(hass, aioclient_mock):
    import pytest_socket, socket
    pytest_socket.enable_socket()
    try:
        socket.create_connection(("127.0.0.1", 11883), timeout=1).close()
    except OSError:
        pytest.skip("Needs a local MQTT broker on :11883 with tests/fake_heater.py running")
    mock_cloud(aioclient_mock)
    entry = MockConfigEntry(domain=DOMAIN, unique_id="a@b.c", data={CONF_EMAIL: "a@b.c", CONF_PASSWORD: "geheim", "ssl_mode": "strict"})
    entry.add_to_hass(hass)
    local = functools.partial(AirrexMqtt, host="127.0.0.1", port=11883, use_tls=False)
    with patch.object(coord_mod, "AirrexMqtt", local), patch.object(coord_mod, "STEP_DELAY_S", 0.2):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        for _ in range(40):
            await asyncio.sleep(0.1); await hass.async_block_till_done()
            s = hass.states.get("climate.halle")
            if s and s.state != "unavailable": break
        s = hass.states.get("climate.halle")
        print(s)
        assert s.state == "off"
        assert s.attributes["current_temperature"] == 12
        assert hass.states.get("sensor.halle_tankstand").state == "80"
        assert hass.states.get("sensor.halle_fehler").state == "Normal"
        assert hass.states.get("binary_sensor.halle_online").state == "on"

        from homeassistant.exceptions import HomeAssistantError
        import paho.mqtt.publish as publish

        async def settle(n=15):
            for _ in range(n):
                await asyncio.sleep(0.1); await hass.async_block_till_done()

        # Einschalten aus der Ferne: klare Fehlermeldung
        with pytest.raises(HomeAssistantError, match="nicht einschalten"):
            await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": "climate.halle", "hvac_mode": "heat"}, blocking=True)
        assert hass.states.get("binary_sensor.halle_fernstart_moglich").state == "off"
        assert hass.states.get("switch.halle_heizen").state == "unavailable"

        # Taster am Gerät drücken
        await hass.async_add_executor_job(lambda: publish.single("test/MCU123/button", "1", hostname="127.0.0.1", port=11883))
        await settle()
        await entry.runtime_data.async_refresh()
        await settle()
        assert hass.states.get("climate.halle").state == "heat"
        assert hass.states.get("binary_sensor.halle_fernstart_moglich").state == "on"

        # Heizen aus = Bereitschaft (5 °C), Heizen an = Wohlfühltemperatur (19 °C)
        await hass.services.async_call("number", "set_value", {"entity_id": "number.halle_wohlfuhltemperatur", "value": 19}, blocking=True)
        await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.halle_heizen"}, blocking=True)
        await settle()
        s = hass.states.get("climate.halle")
        assert s.attributes["temperature"] == 0
        assert hass.states.get("switch.halle_heizen").state == "off"
        assert s.attributes["hvac_action"] == "idle"
        assert hass.states.get("sensor.halle_dieselverbrauch_aktuell").state == "0.0"

        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.halle_heizen"}, blocking=True)
        await entry.runtime_data.async_refresh()
        await settle(25)
        s = hass.states.get("climate.halle")
        assert s.attributes["temperature"] == 19
        assert s.attributes["hvac_action"] == "heating"
        assert hass.states.get("switch.halle_heizen").state == "on"
        assert hass.states.get("sensor.halle_dieselverbrauch_aktuell").state == "1.05"

        # Verbrauch läuft hoch
        await asyncio.sleep(2)
        await entry.runtime_data.async_refresh()
        await settle()
        assert float(hass.states.get("sensor.halle_dieselverbrauch_gesamt").state) > 0

        # Sparbetrieb: Gerätesoll nur 2 K über Raum (12 °C), Anzeige zeigt Wohlfühltemperatur
        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.halle_sparbetrieb"}, blocking=True)
        await settle(25)
        s = hass.states.get("climate.halle")
        assert s.attributes["geraet_solltemperatur"] == 14, s.attributes
        assert s.attributes["temperature"] == 19
        assert hass.states.get("switch.halle_heizen").state == "on"
        await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.halle_heizen"}, blocking=True)
        await settle(25)
        assert hass.states.get("climate.halle").attributes["geraet_solltemperatur"] == 0
        assert hass.states.get("switch.halle_heizen").state == "off"

        # Externer Thermostat
        hass.states.async_set("sensor.fuehler", "17.0")
        hass.config_entries.async_update_entry(entry, options={"allow_remote_off": False, "fuel_rate_lo": 1.05, "fuel_rate_hi": 1.42, "external_sensor": "sensor.fuehler", "external_hysteresis": 0.5, "tank_capacity": 45})
        await settle(5)
        await hass.services.async_call("climate", "set_temperature", {"entity_id": "climate.halle", "temperature": 19}, blocking=True)
        await settle(25)
        s = hass.states.get("climate.halle")
        assert s.attributes["current_temperature"] == 17
        assert s.attributes["temperature"] == 19
        assert s.attributes["geraet_solltemperatur"] == 14  # Sparbetrieb ist noch an
        # Mindestlaufzeit gegen Takten: erst bei deutlichem Überschwingen sofort aus
        hass.states.async_set("sensor.fuehler", "19.2")
        await settle(10)
        assert hass.states.get("climate.halle").attributes["geraet_solltemperatur"] == 14
        hass.states.async_set("sensor.fuehler", "20.5")
        await settle(25)
        assert hass.states.get("climate.halle").attributes["geraet_solltemperatur"] == 0
        assert hass.states.get("switch.halle_heizen").state == "on"  # an, aber kein Wärmebedarf
        await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.halle_sparbetrieb"}, blocking=True)
        hass.states.async_set("sensor.fuehler", "17.0")  # weit unter Soll: Mindestpause egal
        await settle(25)
        assert hass.states.get("climate.halle").attributes["geraet_solltemperatur"] == 18  # 12 + 6, HI
        hass.config_entries.async_update_entry(entry, options={"allow_remote_off": False, "fuel_rate_lo": 1.05, "fuel_rate_hi": 1.42})
        await settle(5)

        # CO-Alarm schaltet aus, auch wenn Ausschalten gesperrt ist
        hass.states.async_set("binary_sensor.co", "off")
        hass.config_entries.async_update_entry(entry, options={"allow_remote_off": False, "fuel_rate_lo": 1.05, "fuel_rate_hi": 1.42, "co_sensor": "binary_sensor.co"})
        await settle(5)
        assert hass.states.get("binary_sensor.halle_co_alarm").state == "off"
        hass.states.async_set("binary_sensor.co", "on")
        await settle(30)
        assert hass.states.get("climate.halle").state == "off"
        assert hass.states.get("binary_sensor.halle_co_alarm").state == "on"
        from homeassistant.components import persistent_notification as pn
        assert any("co" in k for k in pn._async_get_or_create_notifications(hass))
        # wieder einschalten am Gerät (Taster), CO weg
        hass.states.async_set("binary_sensor.co", "off")
        await hass.async_add_executor_job(lambda: publish.single("test/MCU123/button", "1", hostname="127.0.0.1", port=11883))
        await settle()
        await entry.runtime_data.async_refresh()
        await settle()
        hass.config_entries.async_update_entry(entry, options={"allow_remote_off": False, "fuel_rate_lo": 1.05, "fuel_rate_hi": 1.42})
        await settle(5)

        # Regelart „manuell LO“: Bedarf = manuell auf LO, kein Bedarf = Thermostat 0 °C
        hass.states.async_set("sensor.fuehler", "10.0")
        hass.config_entries.async_update_entry(entry, options={"allow_remote_off": False, "fuel_rate_lo": 1.05, "fuel_rate_hi": 1.42, "external_sensor": "sensor.fuehler", "external_hysteresis": 0.5, "control_mode": "manual_lo", "boost_kelvin": 20})
        await settle(5)
        await hass.services.async_call("climate", "set_temperature", {"entity_id": "climate.halle", "temperature": 19}, blocking=True)
        await settle(30)
        s = hass.states.get("climate.halle")
        assert s.attributes["preset_mode"] == "manuell", s.attributes
        assert s.attributes["fan_mode"] == "low", s.attributes
        assert s.attributes["temperature"] == 19
        # Aufheizen auf HI: 9 K unter Ziel, Schwelle 2 K (Neustart der Bedarfsphase nötig)
        hass.config_entries.async_update_entry(entry, options={**entry.options, "boost_kelvin": 2})
        await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.halle_heizen"}, blocking=True)
        await settle(20)
        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.halle_heizen"}, blocking=True)
        await settle(30)
        assert hass.states.get("climate.halle").attributes["fan_mode"] == "high"
        # Sparbetrieb an: trotz großem Abstand LO
        hass.states.async_set("sensor.fuehler", "10.0")
        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.halle_sparbetrieb"}, blocking=True)
        await settle(30)
        assert hass.states.get("climate.halle").attributes["fan_mode"] == "low"
        await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.halle_sparbetrieb"}, blocking=True)
        await settle(30)
        assert hass.states.get("climate.halle").attributes["fan_mode"] == "high"
        # Ziel erreicht: weiter auf LO (halten), erst über Ziel + 0,5 aus
        hass.states.async_set("sensor.fuehler", "19.2")
        await settle(30)
        s = hass.states.get("climate.halle")
        assert s.attributes["fan_mode"] == "low" and s.attributes["preset_mode"] == "manuell", s.attributes
        hass.states.async_set("sensor.fuehler", "20.5")
        await settle(40)
        s = hass.states.get("climate.halle")
        assert s.attributes["preset_mode"] == "thermostat", s.attributes
        assert s.attributes["geraet_solltemperatur"] == 0
        hass.config_entries.async_update_entry(entry, options={"allow_remote_off": False, "fuel_rate_lo": 1.05, "fuel_rate_hi": 1.42})
        await settle(5)

        # Vorheizen: geplanter Zeitpunkt, Start wird berechnet
        import time as _t
        hass.states.async_set("weather.forecast_home", "cloudy", {"temperature": 0.0})
        await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.halle_heizen"}, blocking=True)
        await settle(25)
        await hass.services.async_call("airrex", "vorheizen", {"warm_um": "2099-01-01 08:00:00"}, blocking=True)
        await settle(5)
        assert hass.states.get("datetime.halle_warm_um").state.startswith("2099-01-01")
        assert hass.states.get("sensor.halle_vorheizen_startet").state != "unknown"
        assert hass.states.get("sensor.halle_vorheizzeit").state not in ("unknown", "unavailable")
        # Zeitpunkt jetzt: startet sofort
        coord = entry.runtime_data
        coord.set_preheat(next(iter(coord.devices)), _t.time() + 60)
        await settle(30)
        assert hass.states.get("switch.halle_heizen").state == "on"
        await hass.services.async_call("airrex", "vorheizen_abbrechen", {}, blocking=True)
        await settle(3)
        assert hass.states.get("datetime.halle_warm_um").state == "unknown"

        # Ausschalten und Timer sind standardmäßig gesperrt
        with pytest.raises(HomeAssistantError, match="gesperrt"):
            await hass.services.async_call("climate", "turn_off", {"entity_id": "climate.halle"}, blocking=True)
        with pytest.raises(HomeAssistantError, match="gesperrt"):
            await hass.services.async_call("number", "set_value", {"entity_id": "number.halle_abschalttimer_setzen", "value": 60}, blocking=True)

        # Mit Option erlaubt: Ausschalten geht, Hinweis erscheint
        hass.config_entries.async_update_entry(entry, options={"allow_remote_off": True, "fuel_rate_lo": 1.05, "fuel_rate_hi": 1.42})
        await settle(5)
        await hass.services.async_call("climate", "turn_off", {"entity_id": "climate.halle"}, blocking=True)
        await settle()
        assert hass.states.get("climate.halle").state == "off"
        from homeassistant.components import persistent_notification
        notes = persistent_notification._async_get_or_create_notifications(hass)
        assert any("airrex" in k for k in notes), notes
        # Tankbuch
        await hass.services.async_call("airrex", "tanken", {"liter": 20, "preis_pro_liter": 1.8}, blocking=True)
        await settle(3)
        assert hass.states.get("sensor.halle_getankt_gesamt").state == "20.0"
        assert float(hass.states.get("sensor.halle_diesel_im_tank").state) == 45.0  # 80 % von 45 l + 20 l, begrenzt
        assert hass.states.get("sensor.halle_dieselkosten_gesamt").state == "36.0"
        await hass.services.async_call("airrex", "tankinhalt_setzen", {"liter": 12.5}, blocking=True)
        await settle(3)
        assert hass.states.get("sensor.halle_diesel_im_tank").state == "12.5"
        assert float(hass.states.get("sensor.halle_reichweite").state) > 0

        print(sorted(x.entity_id for x in hass.states.async_all() if "halle" in x.entity_id))
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_options_flow_sections(hass, aioclient_mock):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="z@b.c", data={CONF_EMAIL: "z@b.c", CONF_PASSWORD: "x"})
    entry.add_to_hass(hass)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] is FlowResultType.FORM
    r = await hass.config_entries.options.async_configure(r["flow_id"], {
        "verbrauch": {"tank_capacity": 45, "fuel_rate_lo": 1.05, "fuel_rate_hi": 1.42},
        "thermostat": {"external_hysteresis": 0.5, "learning": True, "min_on_minutes": 10, "min_off_minutes": 5},
        "sicherheit": {"co_threshold": 50, "allow_remote_off": False},
    })
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["tank_capacity"] == 45 and entry.options["min_on_minutes"] == 10
