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

        # Einschalten aus der Ferne wird vom Gerät ignoriert
        await hass.services.async_call("climate", "set_hvac_mode", {"entity_id": "climate.halle", "hvac_mode": "heat"}, blocking=True)
        # Manueller Modus, dann Temperatur: Integration muss erst zurück in den Thermostat-Modus
        await hass.services.async_call("climate", "set_preset_mode", {"entity_id": "climate.halle", "preset_mode": "manuell"}, blocking=True)
        for _ in range(10):
            await asyncio.sleep(0.1); await hass.async_block_till_done()
        assert hass.states.get("climate.halle").attributes["preset_mode"] == "manuell"
        await hass.services.async_call("climate", "set_temperature", {"entity_id": "climate.halle", "temperature": 23}, blocking=True)
        # Mehrere schnelle Änderungen hintereinander
        await asyncio.gather(
            hass.services.async_call("climate", "set_temperature", {"entity_id": "climate.halle", "temperature": 25}, blocking=True),
            hass.services.async_call("climate", "set_temperature", {"entity_id": "climate.halle", "temperature": 18}, blocking=True),
        )
        await hass.services.async_call("number", "set_value", {"entity_id": "number.halle_abschalttimer_setzen", "value": 60}, blocking=True)
        for _ in range(30):
            await asyncio.sleep(0.1); await hass.async_block_till_done()
        s = hass.states.get("climate.halle")
        print(s)
        assert s.state == "off"
        assert s.attributes["preset_mode"] == "thermostat"
        assert s.attributes["temperature"] == 18
        assert hass.states.get("number.halle_abschalttimer_setzen").state == "60.0"
        print(sorted(x.entity_id for x in hass.states.async_all() if "halle" in x.entity_id))
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
