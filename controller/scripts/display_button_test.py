# Проба на дисплея с измислени данни. Без GPIO, релета, разходомер и база - само /dev/ttySC0.
import sys,time,threading,collections
sys.path.insert(0,"/opt/adblue"); sys.dont_write_bytecode=True
from adblue_station import modbus as m
assert not any("gpio" in x.lower() or x.endswith(".hal") for x in sys.modules)
lock=threading.Lock(); t0=time.time()
def log(*a): print(f"{time.time()-t0:6.1f}",*a,flush=True)
H=dict(state="idle",liters=0.0,cal_measured=0.0,cal_target=0.0,pulses_per_liter=94.0,registration="",msg=None,last_liters=0.0,pump_rest_min=0,flow_timeout_s=0)
skip=threading.Event(); reqs=collections.Counter()
def hmi():
    with lock: return dict(H)
def put(**k):
    with lock: H.update(k)
def button(b):
    log("BUTTON",b,"on",H["state"])
    d={"plus":.01,"minus":-.01,"plus_big":.1,"minus_big":-.1}.get(b)
    if H["state"]=="cal_adjust":
        if d: put(cal_target=max(0,round(H["cal_target"]+d,2)))
        elif b in("ok","cancel"): put(state="idle",msg="cal_saved" if b=="ok" else "cal_cancelled"); skip.set()
    elif H["state"]=="dispensing" and b=="stop": put(state="idle",msg="fill_done"); skip.set()
srv=m.ModbusRtuSerial("/dev/ttySC0",115200,1,hmi,button,rs485=True)
orig=srv.respond
last=[0.0]
def respond(f):
    t=time.time(); r=orig(f)
    if f[1]==5 and f[4]==0xff: last[0]=t
    if f[1] not in (3,4) and (f[1]!=1 or t-last[0]<0.6): print(f"{t-t0:8.3f} RX {f.hex(' ')}",flush=True)
    return r
srv.respond=respond
srv.start()
def hold(name,s):
    log("SCREEN",name); e=time.time()+s
    while time.time()<e and not skip.is_set(): time.sleep(.1)
    if skip.is_set(): skip.clear(); time.sleep(6)
end=time.time()+1800
while time.time()<end:
    put(state="cal_adjust",msg=None,cal_measured=20.15,cal_target=20.15); skip.clear(); log("SCREEN calibration")
    while time.time()<end and not skip.is_set(): time.sleep(.1)
    log("RESULT target",H["cal_target"],H["msg"]); time.sleep(5)
log("END")
