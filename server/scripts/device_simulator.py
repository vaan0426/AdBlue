"""Симулатор на колонка – говори със сървъра точно както истинската колонка.

  python scripts/device_simulator.py http://127.0.0.1:8800 local_dev_secrets.json --interval 20

Пази локален списък с карти (като колонката), прави случайни зареждания и ги праща при всяка синхронизация.
Ако сървърът е недостъпен, зарежданията чакат в опашката и се изпращат по-късно – без загуба и без дубликати.
"""
import argparse
import json
import random
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx

p = argparse.ArgumentParser()
p.add_argument("base"); p.add_argument("secrets")
p.add_argument("--interval", type=int, default=20, help="секунди между синхронизациите (истинската: 600)")
p.add_argument("--fills", type=int, default=2, help="зареждания между две синхронизации (максимум)")
a = p.parse_args()

key = json.load(open(a.secrets, encoding="utf-8-sig"))["device_key"]
cards: dict[str, dict] = {}   # локалното копие на колонката
cards_rev = 0
outbox: list[dict] = []       # неизпратени зареждания
K = 94.0                      # импулса/литър (GESPASA MGI-40BLUE, номинално)


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def make_fill():
    roll = random.random()
    if roll < 0.04:
        card = f"{random.randint(5_000_000, 9_000_000):010d}"  # непозната карта (напр. чужда)
        info = {"registration": "?", "company": "?"}
    else:
        card = random.choice(list(cards))
        info = cards[card]
    liters = 0.0 if roll > 0.88 else round(random.uniform(8, 60), 3)  # ~12% с 0 L, както в старите данни
    end = datetime.now(timezone.utc)
    start = end - timedelta(seconds=max(20, liters / 34 * 60 + random.randint(10, 40)))  # помпа 34 L/min
    pulses = round(liters * K)
    tx = {"id": str(uuid.uuid4()), "card": card, "registration": "" if info["registration"] == "?" else info["registration"],
          "started_at": start.isoformat(), "ended_at": end.isoformat(), "liters": pulses / K,
          "pulses": pulses, "pulses_per_liter": K, "stop_reason": "nozzle" if liters else "no_flow_timeout"}
    outbox.append(tx)
    log(f"ЗАРЕЖДАНЕ  карта {card}  {info['registration']:<10} {info['company']:<20} {tx['liters']:7.3f} L"
        + ("   <- непозната карта" if info["registration"] == "?" else "") + ("   <- 0 L" if not liters else ""))


def sync():
    global cards_rev
    body = {"cards_rev": cards_rev, "sw_version": "simulator-0.1", "transactions": outbox[:500],
            "status": {"simulator": True, "outbox": len(outbox), "signal_dbm": random.randint(-95, -65),
                       "tank_temp_c": round(random.uniform(4, 12), 1)}}
    try:
        r = httpx.post(f"{a.base}/api/device/v1/sync", json=body, headers={"Authorization": f"Bearer {key}"}, timeout=30)
        r.raise_for_status()
    except httpx.HTTPError as e:
        log(f"СИНХРОНИЗАЦИЯ НЕУСПЕШНА ({e.__class__.__name__}) – {len(outbox)} зареждания чакат в опашката")
        return
    d = r.json()
    done = set(d["accepted"]) | {x["id"] for x in d["rejected"]}
    outbox[:] = [t for t in outbox if t["id"] not in done]
    c = d["cards"]
    if c["full"]:
        cards.clear()
    for x in c["upsert"]:
        cards[x["card"]] = {"registration": x["registration"], "company": x["company"]}
    for n in c["remove"]:
        cards.pop(n, None)
    changes = "пълен списък" if c["full"] else f"+{len(c['upsert'])} / -{len(c['remove'])} карти"
    log(f"СИНХРОНИЗАЦИЯ OK  изпратени {len(d['accepted'])}, отхвърлени {len(d['rejected'])}; "
        f"карти: {changes} (rev {cards_rev}->{c['rev']}), в паметта {len(cards)}")
    for x in c["remove"]:
        log(f"   карта {x} е СПРЯНА от централата – вече няма да зарежда")
    cards_rev = c["rev"]


log(f"Симулатор на колонка -> {a.base}, синхронизация на {a.interval} s")
sync()
while True:
    for _ in range(random.randint(0, a.fills)):
        if cards:
            make_fill()
    time.sleep(a.interval)
    sync()
