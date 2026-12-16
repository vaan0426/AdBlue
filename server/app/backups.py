"""Копия на данните на колонките (калибрация и настройки). Картите и зарежданията са в своите таблици.

Колонката праща отпечатък при всяка синхронизация: ако е същият – обновява се „последно потвърдено“; ако е нов –
централата иска целите данни. Пазят се последните KEEP различни копия на колонка.
"""
import json
import re
import uuid

from sqlalchemy import delete, insert, select, update

from . import db

T = db.device_backups
KEEP = 30


def latest(conn, device_id: str):
    return conn.execute(select(T).where(T.c.device_id == device_id).order_by(T.c.seen_at.desc()).limit(1)).mappings().first()


def sync(conn, device_id: str, digest: str, data: dict | None, now) -> bool:
    """-> True, ако централата иска целите данни."""
    if not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
        return False  # по-стара програма на колонката
    if conn.execute(update(T).where(T.c.device_id == device_id, T.c.hash == digest).values(seen_at=now)).rowcount:
        return False
    if not data:
        return True
    text = json.dumps(data, ensure_ascii=False)
    if len(text) > 30000:
        return False
    conn.execute(insert(T).values(id=str(uuid.uuid4()), device_id=device_id, hash=digest, data=text, created_at=now, seen_at=now))
    old = conn.execute(select(T.c.id).where(T.c.device_id == device_id).order_by(T.c.seen_at.desc()).offset(KEEP)).scalars().all()
    if old:
        conn.execute(delete(T).where(T.c.id.in_(old)))
    return False


def summary(row) -> dict:
    d = json.loads(row["data"])
    cal, s = d.get("calibration") or {}, d.get("settings") or {}
    disp, duty = s.get("dispense") or {}, s.get("duty") or {}
    return {"id": row["id"], "created_at": db.as_utc(row["created_at"]).isoformat(),
            "seen_at": db.as_utc(row["seen_at"]).isoformat(),
            "pulses_per_liter": cal.get("pulses_per_liter", disp.get("pulses_per_liter")),
            "calibrated_at": cal.get("at"), "calibrated_by": cal.get("by"),
            "pump_on_s": duty.get("max_on_s"), "pump_off_s": duty.get("min_off_s"),
            "max_duration_s": disp.get("max_duration_s"), "max_liters": disp.get("max_liters")}


def listing(conn, device_id: str) -> list[dict]:
    rows = conn.execute(select(T).where(T.c.device_id == device_id).order_by(T.c.seen_at.desc())).mappings().all()
    return [summary(r) for r in rows]


def get(conn, device_id: str, backup_id: str):
    return conn.execute(select(T).where(T.c.device_id == device_id, T.c.id == backup_id)).mappings().first()
