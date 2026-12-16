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
def respond(f):
    r=orig(f)
    key=f[1:6].hex(" ") if f[1] in(1,2,3,4) else f[1:-2].hex(" ")
    if key not in reqs: log("REQ",key,"->",r.hex(" ") if r else None)
    reqs[key]+=1
    return r
srv.respond=respond
srv.start()
def hold(name,s):
    log("SCREEN",name); e=time.time()+s
    while time.time()<e and not skip.is_set(): time.sleep(.1)
    if skip.is_set(): skip.clear(); time.sleep(6)
end=time.time()+900
while time.time()<end:
    put(state="idle",msg=None,liters=0.0,registration=""); hold("idle",8)
    for x in ("unknown_card","pump_rest","busy","unreadable","release_stop","no_flow"):
        put(msg=x); hold("msg "+x,4)
    for reg in ("CB7171CO","БEЗMПC"):
        put(state="authorized",msg=None,registration=reg,liters=0.0,flow_timeout_s=60); hold("fill "+reg,4)
        put(state="dispensing"); e=time.time()+14; log("SCREEN dispensing",reg)
        while time.time()<e and not skip.is_set(): put(liters=round(H["liters"]+.37,2),flow_timeout_s=max(0,H["flow_timeout_s"]-1)); time.sleep(.5)
        skip.clear(); put(state="idle",msg="fill_done"); hold("fill_done",5)
    put(state="cal_adjust",msg=None,cal_measured=20.15,cal_target=20.15); hold("calibration",40)
log("END",dict(reqs))
