"""ТЕСТ НА РЕЛЕТАТА – само с ИЗКЛЮЧЕНО захранване на помпата.
   python3 relay_test.py [порт=8081]  ->  http://<контролер>:8081
Защити: всички релета ИЗКЛ при старт и изход; само едно реле наведнъж; ВКЛ най-много 10 s;
ако страницата не се обади 5 s (затворена/без връзка) – всичко ИЗКЛ."""
import json
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import gpiod
from gpiod.line import Direction, Value

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8081
RELAYS = {"Relay 1": 5, "Relay 2": 6, "Relay 3": 12}
MAX_ON_S, HEARTBEAT_S = 10.0, 5.0

req = gpiod.request_lines("/dev/gpiochip0", consumer="adblue-relay-test", config={
    tuple(RELAYS.values()): gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.INACTIVE)})
lock = threading.Lock()
on_since: dict[str, float] = {}
log: list[str] = []
last_beat = time.time()


def note(msg):
    log.append(f"{time.strftime('%H:%M:%S')}  {msg}")
    del log[:-30]
    print(log[-1], flush=True)


def set_relay(name, on):
    req.set_value(RELAYS[name], Value.ACTIVE if on else Value.INACTIVE)
    if on:
        on_since[name] = time.time()
    else:
        on_since.pop(name, None)


def all_off(reason="ВСИЧКИ ИЗКЛ"):
    with lock:
        for n in RELAYS:
            set_relay(n, False)
    note(reason)


def watchdog():
    while True:
        time.sleep(0.2)
        now = time.time()
        with lock:
            for n, t in list(on_since.items()):
                if now - t >= MAX_ON_S:
                    set_relay(n, False)
                    note(f"{n}: автоматично ИЗКЛ след {MAX_ON_S:.0f} s")
        if on_since and now - last_beat > HEARTBEAT_S:
            all_off("няма връзка със страницата – ВСИЧКИ ИЗКЛ")


def pulse(name, secs):
    with lock:
        for n in RELAYS:
            if n != name:
                set_relay(n, False)
        set_relay(name, True)
    note(f"{name} (BCM{RELAYS[name]}): ВКЛ за {secs:.0f} s")
    time.sleep(secs)
    with lock:
        if name in on_since:
            set_relay(name, False)
    note(f"{name}: ИЗКЛ")


PAGE = """<!doctype html><html lang="bg"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Тест на релетата</title><style>
:root{--bg:#0f1419;--card:#1a222b;--line:#2b3640;--txt:#e6edf3;--mut:#8b98a5;--on:#f0883e;--off:#3a4650;--red:#da3633;--grn:#2ea043}
@media (prefers-color-scheme:light){:root{--bg:#f4f6f8;--card:#fff;--line:#d8dee4;--txt:#1f2328;--mut:#59636e;--off:#d0d7de}}
*{box-sizing:border-box}body{margin:0;padding:16px;font:15px/1.4 system-ui,Segoe UI,sans-serif;background:var(--bg);color:var(--txt)}
.warn{background:#5a1e1e;color:#ffd8d3;border-radius:10px;padding:12px 14px;margin-bottom:14px}
@media (prefers-color-scheme:light){.warn{background:#ffebe9;color:#82071e}}
label.ok{display:flex;gap:10px;align-items:center;font-weight:600;margin:10px 0 16px}label.ok input{width:22px;height:22px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px}
.t{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px}
.n{font-weight:700;font-size:18px}.pin{color:var(--mut);font-size:12px}
.led{width:50px;height:50px;border-radius:50%;background:var(--off);margin:12px 0}.led.on{background:var(--on);box-shadow:0 0 20px var(--on)}
button{font:inherit;font-weight:600;padding:10px 14px;border-radius:8px;border:0;margin:4px 6px 0 0;cursor:pointer;background:var(--grn);color:#fff}
button.off{background:var(--red)}button:disabled{opacity:.35;cursor:not-allowed}
#log{margin-top:16px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px;font:13px ui-monospace,Consolas,monospace;white-space:pre-wrap;max-height:260px;overflow:auto}
</style></head><body>
<div class="warn"><b>⚠ ТЕСТ НА РЕЛЕТАТА.</b> Релетата управляват контактора на помпата. Преди тест <b>изключете захранването на помпата</b>.
Само едно реле наведнъж · ВКЛ най-много 10 s · при затваряне на страницата всичко се изключва.</div>
<label class="ok"><input type="checkbox" id="arm"> Потвърждавам: захранването на помпата е ИЗКЛЮЧЕНО</label>
<div class="grid" id="g"></div>
<button class="off" id="alloff" style="margin-top:14px">ВСИЧКИ ИЗКЛ</button>
<div id="log"></div>
<script>
const g=document.getElementById('g'),arm=document.getElementById('arm');
async function cmd(q){await fetch('/cmd?'+q)}
function build(names){for(const n of names){const d=document.createElement('div');d.className='t';
 d.innerHTML=`<div class=n>${n}</div><div class=pin id="p${n}"></div><div class=led id="l${n}"></div>
 <button data-a="pulse" data-n="${n}">Импулс 2 s</button><button data-a="on" data-n="${n}">ВКЛ (10 s)</button>
 <button class=off data-a="off" data-n="${n}">ИЗКЛ</button>`;g.appendChild(d)}
 g.querySelectorAll('button').forEach(b=>b.onclick=()=>cmd(`a=${b.dataset.a}&n=${encodeURIComponent(b.dataset.n)}`))}
function lockButtons(){g.querySelectorAll('button[data-a=pulse],button[data-a=on]').forEach(b=>b.disabled=!arm.checked)}
arm.onchange=lockButtons;document.getElementById('alloff').onclick=()=>cmd('a=alloff');
let built=false;
async function poll(){try{const s=await (await fetch('/state')).json();
 if(!built){build(Object.keys(s.relays));built=true;lockButtons()}
 for(const [n,v] of Object.entries(s.relays)){document.getElementById('p'+n).textContent=`BCM${v.pin} · ${v.on?'ВКЛ ('+v.secs+' s)':'ИЗКЛ'}`;
  document.getElementById('l'+n).className='led'+(v.on?' on':'')}
 document.getElementById('log').textContent=s.log.slice().reverse().join('\\n');}catch(e){}setTimeout(poll,300)}
poll();
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        global last_beat
        u = urlparse(self.path)
        if u.path == "/":
            return self._send(PAGE.encode(), "text/html; charset=utf-8")
        if u.path == "/state":
            last_beat = time.time()
            now = time.time()
            with lock:
                st = {n: {"pin": p, "on": n in on_since, "secs": round(now - on_since[n], 1) if n in on_since else 0}
                      for n, p in RELAYS.items()}
            return self._send(json.dumps({"relays": st, "log": log}).encode(), "application/json")
        if u.path == "/cmd":
            q = parse_qs(u.query)
            a, n = q.get("a", [""])[0], q.get("n", [""])[0]
            if a == "alloff":
                all_off()
            elif n in RELAYS and a == "off":
                with lock:
                    set_relay(n, False)
                note(f"{n}: ИЗКЛ")
            elif n in RELAYS and a == "pulse":
                threading.Thread(target=pulse, args=(n, 2.0), daemon=True).start()
            elif n in RELAYS and a == "on":
                with lock:
                    for o in RELAYS:
                        if o != n:
                            set_relay(o, False)
                    set_relay(n, True)
                note(f"{n} (BCM{RELAYS[n]}): ВКЛ (автоматично ИЗКЛ след {MAX_ON_S:.0f} s)")
            return self._send(b"ok", "text/plain")
        self.send_error(404)

    def _send(self, body, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def shutdown(*_):
    all_off("изход – ВСИЧКИ ИЗКЛ")
    req.release()
    sys.exit(0)


signal.signal(signal.SIGTERM, shutdown)
signal.signal(signal.SIGINT, shutdown)
all_off("старт – всички релета ИЗКЛ")
threading.Thread(target=watchdog, daemon=True).start()
ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
