# Simulated AH-500i for tests: python tests/fake_heater.py <port> <mcu_id>
# Behaves like the real device as seen in debug logs (December 2026).
import json, sys, paho.mqtt.client as mqtt

MID = sys.argv[2]
PORT = int(sys.argv[1])
st = {"0": "0", "1": "ESMLNOX", "2": "0", "3": "0", "4": "12", "5": "20", "6": "0", "7": "4",
      "8": "0", "9": "0", "10": "0", "11": "00037", "12": "230", "13": "0", "14": "C", "15": "16",
      "16": "0000", "17": "1", "18": "0", "19": "0000", "100": "01", "101": "m",
      "102": "aabbccddeeff", "103": "2004", "104": "ESMLNOX", "105": MID, "106": "-50"}



def update_burn():
    # Thermostat: brennt, wenn eingeschaltet und Raum unter Soll
    on = st["2"] == "1" and (st["3"] == "1" or int(st["5"]) > int(st["4"]))
    st["10"] = "1" if on else "0"


def pub_state(c):
    update_burn()
    c.publish(f"hebsiba/device/state/{MID}", json.dumps(st), qos=1)


def respond(c, cmd, value):
    c.publish(f"hebsiba/device/{MID}", json.dumps({"device_response_type": 1, "response": {
        "result": "1", "command": cmd, "value": value, "originate": "1", "address": "01"}}), qos=1)


def on_msg(c, u, m):

    if m.topic.endswith("/button"):  # simuliert den Einschalttaster am Gerät
        st["2"] = "1" if st["2"] == "0" else "0"
        pub_state(c)
        return
    p = json.loads(m.payload)
    if p["app_req_type"] == 9:
        pub_state(c)
        return
    r = p["request"]
    cmd, v = r["command"], r["value"]
    if cmd == "1":
        if v == "0":  # Ausschalten geht, Einschalten aus der Ferne nicht (wie echtes Gerät)
            st["2"] = "0"
            st["10"] = "0"
        respond(c, cmd, v)
    elif cmd == "2":
        st["3"] = v
        pub_state(c)
        respond(c, cmd, v)
    elif cmd in ("3", "4"):
        if st["3"] == "0":
            t = int(st["5"]) + (1 if cmd == "3" else -1)
            st["5"] = f"{max(0, min(40, t)):02d}"
            respond(c, cmd, st["5"])
        else:
            # Manuell: Pfeiltasten wählen die Stufe (1017: 1 = LO, 2 = HI)
            st["17"] = "2" if cmd == "3" else "1"
            respond(c, cmd, st["17"])
            pub_state(c)
    elif cmd == "5":
        st["19"] = f"{int(v):04d}"
        respond(c, cmd, v)
    elif cmd == "6":
        st["6"] = v
        respond(c, cmd, v)
    elif cmd == "a":
        respond(c, "49", v)


c = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id="heater")
c.on_message = on_msg
def on_connect(c, u, f, rc, p):
    c.subscribe(f"hebsiba/app/{MID}", qos=1)
    c.subscribe(f"test/{MID}/button", qos=1)


c.on_connect = on_connect
c.connect("127.0.0.1", PORT)
c.loop_forever()
