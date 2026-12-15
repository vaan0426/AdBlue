"""Административни команди.

  python manage.py create-user ivan --role admin          (паролата се пита или се взема от ADMIN_PASSWORD)
  python manage.py create-device bozhurishte-1 --site "Божурище" --name "Колонка Божурище"
  python manage.py create-api-client erp --name "Външна система"
  python manage.py import-registry ..\\data\\cards_registry.json
  python manage.py import-legacy-csv Export_adblue-6-10.csv Export_adblue-7-10.csv

Базата се взема от DATABASE_URL (по подразбиране sqlite:///./adblue.db).
"""
import argparse
import csv
import getpass
import json
import os
import re
import sys
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import insert, select, update

from app import cardstore, db, security
from app.config import load_settings
from app.normalize import normalize_card

LEGACY_NS = uuid.UUID("6f1c2a4e-0d7b-4d55-9a57-0e3b1a6c5a10")


def engine():
    e = db.make_engine(load_settings().database_url)
    db.init_db(e)
    return e


def cmd_create_user(a):
    pw = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Парола: ")
    if len(pw) < 10:
        sys.exit("Паролата трябва да е поне 10 знака.")
    with engine().begin() as c:
        row = c.execute(select(db.users.c.id).where(db.users.c.username == a.username)).first()
        vals = {"password_hash": security.hash_password(pw), "role": a.role, "active": True}
        if row:
            c.execute(update(db.users).where(db.users.c.id == row.id).values(**vals))
            print(f"Обновен потребител {a.username} ({a.role})")
        else:
            c.execute(insert(db.users).values(username=a.username, **vals))
            print(f"Създаден потребител {a.username} ({a.role})")


def cmd_create_device(a):
    key = security.new_token()
    with engine().begin() as c:
        site_id = cardstore.get_or_create(c, db.sites, a.site)
        vals = {"name": a.name or a.device_id, "site_id": site_id,
                "key_hash": security.token_hash(key), "active": True}
        if c.execute(select(db.devices.c.id).where(db.devices.c.id == a.device_id)).first():
            c.execute(update(db.devices).where(db.devices.c.id == a.device_id).values(**vals))
            print("Колонката съществува – издаден е НОВ ключ, старият вече не работи.")
        else:
            c.execute(insert(db.devices).values(id=a.device_id, **vals))
    print(f"Колонка: {a.device_id}  обект: {a.site}")
    print(f"КЛЮЧ (показва се само сега, запишете го в конфигурацията на колонката):\n{key}")


def cmd_create_api_client(a):
    key = security.new_token()
    with engine().begin() as c:
        vals = {"name": a.name or a.client_id, "key_hash": security.token_hash(key), "active": True}
        if c.execute(select(db.api_clients.c.id).where(db.api_clients.c.id == a.client_id)).first():
            c.execute(update(db.api_clients).where(db.api_clients.c.id == a.client_id).values(**vals))
            print("Клиентът съществува – издаден е НОВ ключ, старият вече не работи.")
        else:
            c.execute(insert(db.api_clients).values(id=a.client_id, **vals))
    print(f"API клиент: {a.client_id}")
    print(f"X-API-Key (показва се само сега):\n{key}")


def cmd_import_registry(a):
    with open(a.path, encoding="utf-8-sig") as f:
        items = json.load(f)
    stats = {"created": 0, "updated": 0, "unchanged": 0, "errors": 0}
    with engine().begin() as c:
        for it in items:
            m = re.search(r"в старата база: ([^)]+)\)", it.get("flags") or "")
            try:
                r = cardstore.upsert_card(
                    c, card_number=it["card_number"], registration=it["registration"],
                    company=it.get("company") or "", active=True, note="внос от стария регистър",
                    actor="import", legacy_number=m.group(1) if m else None)
                stats[r] += 1
            except (ValueError, KeyError) as e:
                stats["errors"] += 1
                print(f"  ГРЕШКА {it.get('card_number')}: {e}")
    print("Внос на карти:", stats)


def cmd_import_legacy_csv(a):
    tz = ZoneInfo("Europe/Sofia")
    total, stats = 0, {"accepted": 0, "rejected": 0}
    with engine().begin() as c:
        for path in a.paths:
            with open(path, encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f, delimiter=";"):
                    ts = (r.get("Дата/час") or "").strip()
                    if not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", ts):
                        continue  # ред „ОБЩО“ и подобни
                    total += 1
                    try:
                        card = normalize_card(r["Карта"])
                    except ValueError:
                        stats["rejected"] += 1
                        continue
                    site = (r.get("Обект") or "").strip() or "неизвестен"
                    qty = (r.get("Количество") or "0").strip()
                    started = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz)
                    # детерминиран UUID -> повторен внос на същия файл не дублира
                    tid = uuid.uuid5(LEGACY_NS, f"{ts}|{card}|{qty}|{site}")
                    tx = {"id": str(tid), "card": card, "registration": r.get("Машина", ""),
                          "started_at": started.isoformat(), "liters": float(qty),
                          "status": "legacy", "flags": ["legacy_import"]}
                    acc, rej = cardstore.store_transactions(
                        c, None, [tx], db.utcnow(), site_id=cardstore.get_or_create(c, db.sites, site))
                    stats["accepted"] += len(acc)
                    stats["rejected"] += len(rej)
                    for x in rej:
                        print(f"  ОТХВЪРЛЕН {ts} {card}: {x['error']}")
    print(f"Редове със зареждане: {total}  ->", stats)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("create-user"); s.add_argument("username"); s.add_argument("--role", choices=["admin", "viewer"], default="viewer"); s.set_defaults(fn=cmd_create_user)
    s = sp.add_parser("create-device"); s.add_argument("device_id"); s.add_argument("--site", required=True); s.add_argument("--name"); s.set_defaults(fn=cmd_create_device)
    s = sp.add_parser("create-api-client"); s.add_argument("client_id"); s.add_argument("--name"); s.set_defaults(fn=cmd_create_api_client)
    s = sp.add_parser("import-registry"); s.add_argument("path"); s.set_defaults(fn=cmd_import_registry)
    s = sp.add_parser("import-legacy-csv"); s.add_argument("paths", nargs="+"); s.set_defaults(fn=cmd_import_legacy_csv)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
