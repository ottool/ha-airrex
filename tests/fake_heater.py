# Simulated AH-500i for tests: python tests/fake_heater.py <port> <mcu_id>
import json, sys, time, paho.mqtt.client as mqtt
MID=sys.argv[2]; port=int(sys.argv[1])
st={"0":"","104":"ESMLNOX","100":"01","102":"aa:bb:cc:dd:ee:ff","103":"1.2.3","105":MID,"106":"-61",
 "2":"0","3":"0","4":"12","5":"20","6":"0","7":"4","8":"0","9":"1","10":"0","11":"1234","12":"230.1","13":"0.4","14":"C","15":"12.0","16":"0","17":"1","18":"0","19":"0"}
del st["0"]; st["0"]="x"
def pub(c): c.publish(f"hebsiba/device/state/{MID}", json.dumps(st), qos=1)
def on_msg(c,u,m):
    p=json.loads(m.payload); print("heater got",p,flush=True)
    if p["app_req_type"]==9: pub(c); return
    r=p["request"]; cmd=r["command"]; v=r["value"]
    if cmd=="1": st["2"]=v; st["10"]="1" if v=="1" else "0"
    elif cmd=="2": st["3"]=v
    elif cmd=="3": st["5"]=str(int(st["5"])+1)
    elif cmd=="4": st["5"]=str(int(st["5"])-1)
    elif cmd=="5": st["19"]=v
    elif cmd=="6": st["6"]=v
    elif cmd=="a": st["17"]="2" if v=="1" else "1"
    c.publish(f"hebsiba/device/{MID}", json.dumps({"device_response_type":1,"response":{"result":"1"}}), qos=1)
c=mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, client_id="heater")
c.on_message=on_msg
c.on_connect=lambda c,u,f,rc,p: c.subscribe(f"hebsiba/app/{MID}",qos=1)
c.connect("127.0.0.1",port); c.loop_forever()
