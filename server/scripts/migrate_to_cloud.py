"""Еднократно пренасяне от локалната база (SQLite) в облачната (PostgreSQL на Render).

Пренася: фирми, обекти, карти (с rev) и РЕАЛНИТЕ зареждания от стария портал (status='legacy').
НЕ пренася: пробните зареждания от симулатора, потребители, сесии, ключове.
Създава наново: администратор, колонка bozhurishte-1, API клиент – с НОВИ пароли/ключове,
записани в ..\\secrets\\cloud_secrets.json (не се показват на екрана).

  cd server
  .\\.venv\\Scripts\\python scripts\\migrate_to_cloud.py
  (пита за External Database URL от Render – въвеждането е скрито)
"""
import getpass
import json
import secrets as pysecrets
import string
import sys
from pathlib import Path

from sqlalchemy import func, insert, select, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import db, security  # noqa: E402
from app.config import normalize_db_url  # noqa: E402

HERE = Path(__file__).resolve().parents[1]
SRC = HERE / "local_dev.db"
OUT = HERE.parent / "secrets" / "cloud_secrets.json"
DEVICE_ID, DEVICE_NAME, API_CLIENT, ADMIN = "bozhurishte-1", "Колонка Божурище", "erp", "ivan"


def main():
    url = getpass.getpass("Постави External Database URL от Render (не се вижда) и Enter: ").strip()
    if not url.startswith(("postgres://", "postgresql://")):
        sys.exit("Това не прилича на адрес на PostgreSQL (трябва да започва с postgresql://).")
    src = db.make_engine(f"sqlite:///{SRC}")
    dst = db.make_engine(normalize_db_url(url))
    db.init_db(dst)

    with dst.begin() as d:
        if d.execute(select(func.count()).select_from(db.transactions)).scalar():
            sys.exit("Облачната база вече има зареждания – пренасянето е направено. Нищо не е променено.")

    with src.connect() as s, dst.begin() as d:
        def copy(table, where=None, drop=()):
            q = select(table) if where is None else select(table).where(where)
            rows = []
            for r in s.execute(q).mappings():
                row = {k: (db.as_utc(v) if k in ("updated_at", "started_at", "ended_at", "received_at") else v)
                       for k, v in r.items() if k not in drop}
                rows.append(row)
            for i in range(0, len(rows), 2000):
                d.execute(insert(table), rows[i:i + 2000])
            print(f"  {table.name}: {len(rows)}")
            return rows

        print("Пренасяне:")
        copy(db.companies)
        sites = copy(db.sites)
        cards = copy(db.cards)
        copy(db.transactions, db.transactions.c.status == "legacy", drop=("seq",))
        max_rev = max((c["rev"] for c in cards), default=0)
        d.execute(db.meta.update().where(db.meta.c.key == "card_rev").values(value=max_rev))
        for t in ("companies", "sites") if d.dialect.name == "postgresql" else ():  # броячите след изрични id
            d.execute(text(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), "
                           f"COALESCE((SELECT MAX(id) FROM {t}), 1))"))

        alphabet = string.ascii_letters + string.digits
        admin_pw = "".join(pysecrets.choice(alphabet) for _ in range(16))
        device_key, api_key = security.new_token(), security.new_token()
        d.execute(insert(db.users).values(username=ADMIN, password_hash=security.hash_password(admin_pw),
                                          role="admin", active=True))
        d.execute(insert(db.devices).values(id=DEVICE_ID, name=DEVICE_NAME, site_id=sites[0]["id"],
                                            key_hash=security.token_hash(device_key), active=True))
        d.execute(insert(db.api_clients).values(id=API_CLIENT, name="Външна система",
                                                key_hash=security.token_hash(api_key), active=True))

    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"admin_user": ADMIN, "admin_password": admin_pw, "device_id": DEVICE_ID,
                               "device_key": device_key, "api_client": API_CLIENT, "api_key": api_key},
                              ensure_ascii=False, indent=2), "utf-8")
    print(f"\nГОТОВО. Администратор „{ADMIN}“, колонка {DEVICE_ID}, API клиент {API_CLIENT}.")
    print(f"Паролата и ключовете са записани в: {OUT}")


if __name__ == "__main__":
    main()
