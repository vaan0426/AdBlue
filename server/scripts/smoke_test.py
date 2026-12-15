"""Проверка на работещ сървър по HTTP – както колонка, външна система и потребител.
   python scripts/smoke_test.py http://127.0.0.1:8800 local_dev_secrets.json"""
import json
import sys
import uuid
from datetime import datetime, timedelta, timezone

import httpx

base, secrets_path = sys.argv[1], sys.argv[2]
s = json.load(open(secrets_path, encoding="utf-8-sig"))
ok = lambda cond, msg: print(("OK   " if cond else "FAIL ") + msg) or cond

with httpx.Client(base_url=base, timeout=20) as c:
    # 1. Колонката: първа синхронизация
    dev = {"Authorization": f"Bearer {s['device_key']}"}
    r = c.post("/api/device/v1/sync", headers={**dev, "Accept-Encoding": "gzip"}, json={"cards_rev": 0, "sw_version": "smoke"})
    d = r.json()
    ok(r.status_code == 200 and d["cards"]["full"] and len(d["cards"]["upsert"]) == 361,
       f"колонка: пълен списък {len(d['cards']['upsert'])} карти, rev={d['cards']['rev']}, "
       f"компресирано: {r.headers.get('content-encoding')}, ~{len(r.content) if r.headers.get('content-encoding') is None else 'gzip'}")
    rev = d["cards"]["rev"]

    tx = {"id": str(uuid.uuid4()), "card": "0001193046", "started_at": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
          "liters": 41.27, "pulses": 3879, "pulses_per_liter": 94.0, "stop_reason": "nozzle"}
    d = c.post("/api/device/v1/sync", headers=dev, json={"cards_rev": rev, "transactions": [tx], "status": {"signal_dbm": -73}}).json()
    ok(d["accepted"] == [tx["id"]] and d["cards"]["upsert"] == [], "колонка: зареждане прието, делта на картите празна")

    # 2. Уеб потребител
    r = c.post("/api/admin/login", json={"username": s["admin_user"], "password": s["admin_password"]})
    ok(r.status_code == 200, "вход в уеб интерфейса")
    t = c.get("/api/admin/transactions?limit=1").json()
    ok(t["rows"][0]["registration"] == "CB2652CO" and t["total_count"] == 5543, f"последно зареждане: {t['rows'][0]['registration']} {t['rows'][0]['liters']} L; общо {t['total_count']}")
    for kind in ("by-vehicle", "by-company", "by-day", "anomalies"):
        rep = c.get(f"/api/admin/reports/{kind}?date_from=2026-06-01&date_to=2026-10-31").json()
        print(f"     справка {rep['title']:<10} {len(rep['rows']):>4} реда, {rep['totals']['liters']:>10.1f} L, 0 L: {rep['totals']['zero_fills']}")
    comp = c.get("/api/admin/reports/by-company").json()["rows"]
    for r_ in comp:
        print(f"       {r_['company']:<22} {r_['vehicles']:>4} МПС {r_['fills']:>5} зар. {r_['liters']:>10.1f} L")
    csv_head = c.get("/api/admin/transactions.csv?date_from=2026-08-08&date_to=2026-08-08").text.splitlines()[:2]
    ok(csv_head[0].lstrip("﻿").startswith('"Дата/час";"Обект"'), f"CSV експорт: {csv_head[1]}")

    # 3. Външна система
    api = {"X-API-Key": s["api_key"]}
    p = c.get("/api/v1/transactions?limit=500", headers=api).json()
    ok(len(p["items"]) == 500 and p["has_more"], f"външно API: 1-ва страница 500 записа, next_seq={p['next_seq']}")
    n, cur = 500, p["next_seq"]
    while p["has_more"]:
        p = c.get(f"/api/v1/transactions?since_seq={cur}&limit=5000", headers=api).json()
        n += len(p["items"]); cur = p["next_seq"]
    ok(n >= 5542, f"външно API: изтеглени {n} записа (новото зареждане идва след 30 s буфер)")
    ok(len(c.get("/api/v1/cards?active=true", headers=api).json()) == 361, "външно API: 361 активни карти")
    ok(c.get("/api/v1/transactions", headers={"X-API-Key": "грешен".encode().hex()}).status_code == 401, "външно API: грешен ключ -> 401")
    ok("/api/v1/transactions" in c.get("/api/openapi.json").json()["paths"], "документация /api/docs")
