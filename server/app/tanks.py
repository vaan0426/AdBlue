"""Резервоар на колонката: обем, доливане и текущо ниво.

Нивото = последното зададено ниво (или 0 преди първото доливане, ако ниво не е задавано)
         + доливанията след него
         − всичко, отчетено от брояча на колонката и получено в централата след него.
Калибровъчните наливания също се изваждат – и те излизат от резервоара (ако се връщат обратно,
нивото се поправя със „Задай ниво“).
"""
from datetime import datetime, timedelta

from sqlalchemy import desc, func, insert, select
from sqlalchemy.engine import Connection

from . import cardstore, db

KINDS = {"capacity": "Обем", "refill": "Доливане", "level": "Зададено ниво"}
MAX_L = 100_000
AVG_DAYS = 14          # средният разход на ден се смята за последните 14 дни
LOW_PCT, WARN_PCT = 10, 25


def _iso(dt):
    dt = db.as_utc(dt)
    return dt.isoformat() if dt else None


def _last(conn: Connection, device_id: str, kind: str):
    t = db.tank_log
    return conn.execute(select(t).where(t.c.device_id == device_id, t.c.kind == kind)
                        .order_by(desc(t.c.at), desc(t.c.id)).limit(1)).mappings().first()


def summary(conn: Connection, device_id: str, now: datetime) -> dict:
    t, tx = db.tank_log, db.transactions
    cap_row, lvl = _last(conn, device_id, "capacity"), _last(conn, device_id, "level")
    capacity = cap_row["liters"] if cap_row else None
    q = select(func.coalesce(func.sum(t.c.liters), 0), func.min(t.c.at)).where(
        t.c.device_id == device_id, t.c.kind == "refill")
    if lvl:
        q = q.where(t.c.at > lvl["at"])
    refilled, first_refill = conn.execute(q).one()
    start = lvl["at"] if lvl else first_refill
    level = dispensed = None
    if start is not None:
        # По часа на получаване в централата, не по часовника на колонката: след спрян ток той изостава
        # (изтощена батерия), а колонката се обажда всяка минута – получаването е почти реалният час.
        ml = conn.execute(select(func.coalesce(func.sum(tx.c.volume_ml), 0)).where(
            tx.c.device_id == device_id, tx.c.received_at > start)).scalar()
        dispensed = ml / 1000
        level = (lvl["liters"] if lvl else 0) + float(refilled) - dispensed

    since = now - timedelta(days=AVG_DAYS)
    ml, first = conn.execute(select(func.coalesce(func.sum(tx.c.volume_ml), 0), func.min(tx.c.started_at)).where(
        tx.c.device_id == device_id, tx.c.started_at >= since)).one()
    avg = None
    if first is not None:
        days = min(AVG_DAYS, max(1.0, (now - db.as_utc(first)).total_seconds() / 86400))
        avg = ml / 1000 / days
    pct = level / capacity * 100 if level is not None and capacity else None
    if level is None:
        state = "unset"
    elif level <= 0:
        state = "empty"
    elif pct is None:
        state = "ok"
    elif pct > 102:
        state = "over"
    elif pct < LOW_PCT:
        state = "low"
    elif pct < WARN_PCT:
        state = "warn"
    else:
        state = "ok"
    ref = _last(conn, device_id, "refill")
    return {
        "capacity_l": capacity, "level_l": None if level is None else round(level, 1),
        "percent": None if pct is None else round(pct, 1), "state": state,
        "since": _iso(start), "dispensed_l": None if dispensed is None else round(dispensed, 1),
        "avg_daily_l": None if avg is None else round(avg, 1),
        "days_left": round(level / avg, 1) if level is not None and level > 0 and avg else None,
        "last_refill": {"at": _iso(ref["at"]), "liters": ref["liters"], "by": ref["created_by"]} if ref else None,
    }


def history(conn: Connection, device_id: str, limit: int = 10) -> list[dict]:
    t = db.tank_log
    rows = conn.execute(select(t).where(t.c.device_id == device_id)
                        .order_by(desc(t.c.at), desc(t.c.id)).limit(limit)).mappings().all()
    return [{"at": _iso(r["at"]), "kind": r["kind"], "title": KINDS.get(r["kind"], r["kind"]),
             "liters": r["liters"], "note": r["note"], "by": r["created_by"]} for r in rows]


def add(conn: Connection, device_id: str, kind: str, liters: float, note: str, user: str, now: datetime) -> None:
    """Записва операция. ValueError с текст за потребителя при невалидна стойност."""
    if kind not in KINDS:
        raise ValueError("непознато действие")
    cap = _last(conn, device_id, "capacity")
    capacity = cap["liters"] if cap else None
    if kind == "capacity" and not 1 <= liters <= MAX_L:
        raise ValueError(f"обемът трябва да е от 1 до {MAX_L:,} L".replace(",", " "))
    if kind == "refill":
        if not 0 < liters <= MAX_L:
            raise ValueError("доливането трябва да е повече от 0 L")
        if capacity and liters > capacity:
            raise ValueError(f"доливането е повече от целия резервоар ({capacity:g} L)")
    if kind == "level":
        if liters < 0:
            raise ValueError("нивото не може да е под 0 L")
        if liters > (capacity or MAX_L):
            raise ValueError(f"нивото е повече от обема на резервоара ({capacity:g} L)" if capacity else "твърде голямо число")
    conn.execute(insert(db.tank_log).values(device_id=device_id, at=now, kind=kind, liters=liters,
                                            note=note.strip(), created_by=user))
    cardstore.audit(conn, user, f"tank_{kind}", {"device": device_id, "liters": liters, "note": note.strip()})
