"""Наблюдение на входовете на живо в браузъра – САМО ЧЕТЕНЕ (не заявява изходи, не пипа релетата).
   python3 monitor.py [порт=8080] [debounce_ms=2]   ->  http://<контролер>:8080
"""
import glob
import json
import os
import select
import struct
import sys
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import gpiod
from gpiod.edge_event import EdgeEvent
from gpiod.line import Direction, Edge, Value

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
DEB_MS = float(sys.argv[2]) if len(sys.argv) > 2 else 2.0
K = 94.0  # импулса/литър (номинално), само за показване
PINS = {"DI1": 13, "DI2": 19, "DI3": 16, "DI4": 26, "DI5": 20, "DI6": 21, "PWRFAIL": 18}
OFF2NAME = {v: k for k, v in PINS.items()}

lock = threading.Lock()
st = {n: {"pin": p, "value": None, "pulses": 0, "edges": 0, "last": None, "times": []} for n, p in PINS.items()}
card = {"last": None, "at": None, "count": 0}
started = time.time()

req = gpiod.request_lines("/dev/gpiochip0", consumer="adblue-monitor", config={
    tuple(PINS.values()): gpiod.LineSettings(direction=Direction.INPUT, edge_detection=Edge.BOTH,
                                             debounce_period=timedelta(microseconds=int(DEB_MS * 1000)))})


def read_values():
    vals = req.get_values()
    with lock:
        for (n, s), v in zip(st.items(), vals):
            s["value"] = 1 if v == Value.ACTIVE else 0


def gpio_loop():
    read_values()
    while True:
        if req.wait_edge_events(timedelta(milliseconds=200)):
            now = time.time()
            for ev in req.read_edge_events():
                with lock:
                    s = st[OFF2NAME[ev.line_offset]]
                    s["edges"] += 1
                    s["last"] = now
                    if ev.event_type == EdgeEvent.Type.FALLING_EDGE:
                        s["pulses"] += 1
                        s["times"].append(now)
        read_values()


KEYS = {2: "1", 3: "2", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7", 9: "8", 10: "9", 11: "0",
        30: "A", 48: "B", 46: "C", 32: "D", 18: "E", 33: "F"}


def rfid_loop():
    fmt = "llHHi"
    sz = struct.calcsize(fmt)
    paths = glob.glob("/dev/input/by-id/*event-kbd")
    if not paths:
        return
    fd = os.open(paths[0], os.O_RDONLY)
    buf = ""
    while True:
        data = os.read(fd, sz * 32)
        for i in range(0, len(data) - sz + 1, sz):
            _, _, typ, code, val = struct.unpack(fmt, data[i:i + sz])
            if typ == 1 and val == 1:
                if code in (28, 96):
                    with lock:
                        card.update(last=buf, at=time.time(), count=card["count"] + 1)
                    buf = ""
                else:
                    buf += KEYS.get(code, "?")


def snapshot():
    now = time.time()
    with lock:
        out = {}
        for n, s in st.items():
            s["times"] = [t for t in s["times"] if now - t <= 1.0]
            out[n] = {"pin": s["pin"], "value": s["value"], "pulses": s["pulses"], "edges": s["edges"],
                      "rate": len(s["times"]), "ago": None if s["last"] is None else round(now - s["last"], 1)}
        return {"inputs": out, "card": {**card, "ago": None if card["at"] is None else round(now - card["at"], 1)},
                "k": K, "debounce_ms": DEB_MS, "uptime": round(now - started), "time": time.strftime("%H:%M:%S")}


PAGE = """<!doctype html><html lang="bg"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Входове – AdBlue контролер</title>
<style>
:root{--bg:#0f1419;--card:#1a222b;--line:#2b3640;--txt:#e6edf3;--mut:#8b98a5;--on:#2ea043;--off:#3a4650;--hot:#f0883e}
@media (prefers-color-scheme:light){:root{--bg:#f4f6f8;--card:#fff;--line:#d8dee4;--txt:#1f2328;--mut:#59636e;--off:#d0d7de}}
*{box-sizing:border-box}body{margin:0;font:15px/1.4 system-ui,Segoe UI,sans-serif;background:var(--bg);color:var(--txt);padding:16px}
h1{font-size:18px;margin:0 0 4px}.sub{color:var(--mut);font-size:13px;margin-bottom:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:12px}
.t{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px}
.n{font-weight:700;font-size:17px}.pin{color:var(--mut);font-size:12px}
.led{width:46px;height:46px;border-radius:50%;background:var(--off);margin:10px 0;transition:background .05s}
.led.on{background:var(--on);box-shadow:0 0 18px var(--on)}.led.flash{background:var(--hot);box-shadow:0 0 18px var(--hot)}
.big{font-size:28px;font-weight:700;font-variant-numeric:tabular-nums}.mut{color:var(--mut);font-size:12px}
.cardbox{margin-top:14px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px}
.cardno{font:700 30px ui-monospace,Consolas,monospace;letter-spacing:1px}
button{margin-top:14px;font:inherit;padding:8px 14px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--txt);cursor:pointer}
</style></head><body>
<h1>Входове на контролера – на живо</h1>
<div class="sub">Само четене · филтър <span id="deb"></span> ms · <span id="clk"></span> · зелено = контактът е затворен, оранжево = току-що импулс</div>
<div class="grid" id="g"></div>
<div class="cardbox"><div class="mut">Последна карта (RFID)</div><div class="cardno" id="card">—</div><div class="mut" id="cardinfo"></div></div>
<button id="reset">Нулирай броячите</button>
<script>
const g=document.getElementById('g');let base={};
function tile(n){const d=document.createElement('div');d.className='t';d.id='t'+n;
 d.innerHTML=`<div class=n>${n}</div><div class=pin id=p${n}></div><div class=led id=l${n}></div>
 <div class=big id=c${n}>0</div><div class=mut id=r${n}></div>`;g.appendChild(d)}
async function poll(){try{const s=await (await fetch('/state')).json();
 document.getElementById('deb').textContent=s.debounce_ms;document.getElementById('clk').textContent=s.time;
 for(const [n,v] of Object.entries(s.inputs)){if(!document.getElementById('t'+n))tile(n);
  const p=v.pulses-(base[n]||0);document.getElementById('p'+n).textContent='BCM'+v.pin+' · стойност '+v.value;
  const l=document.getElementById('l'+n);l.className='led'+(v.ago!==null&&v.ago<0.3?' flash':(v.value===0?' on':''));
  document.getElementById('c'+n).textContent=p;
  document.getElementById('r'+n).textContent=v.rate+' имп/с'+(n==='DI1'?` · ${(p/s.k).toFixed(2)} L · ${(v.rate*60/s.k).toFixed(1)} L/min`:'');}
 const c=s.card;document.getElementById('card').textContent=c.last||'—';
 document.getElementById('cardinfo').textContent=c.last?`преди ${c.ago} s · общо прочетени: ${c.count}`:'поднесете карта към четеца';
}catch(e){}setTimeout(poll,200)}
document.getElementById('reset').onclick=async()=>{const s=await (await fetch('/state')).json();
 for(const [n,v] of Object.entries(s.inputs))base[n]=v.pulses};
poll();
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/state"):
            body, ctype = json.dumps(snapshot()).encode(), "application/json"
        elif self.path == "/":
            body, ctype = PAGE.encode(), "text/html; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


threading.Thread(target=gpio_loop, daemon=True).start()
threading.Thread(target=rfid_loop, daemon=True).start()
print(f"монитор на http://0.0.0.0:{PORT}  (филтър {DEB_MS} ms)", flush=True)
ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
