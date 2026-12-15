"""Справки. Агрегирането е в Python (обемът е хиляди записи/месец), за да е еднакво в SQLite и PostgreSQL
и дните да се режат по българско време."""
from collections import defaultdict
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select
from sqlalchemy.engine import Connection

from . import db
from .normalize import normalize_registration

KINDS = {
    "by-vehicle": "По МПС",
    "by-company": "По фирма",
    "by-day": "По дни",
    "anomalies": "Аномалии",
}
ANOMALY_FLAGS = {"unknown_card", "inactive_card", "clock_suspect"}

COLUMNS = {
    "by-vehicle": [("registration", "МПС"), ("company", "Фирма"), ("cards", "Карти"), ("fills", "Зареждания"),
                   ("zero_fills", "С 0 L"), ("liters", "Литри"), ("avg_liters", "Средно L"),
                   ("first_fill", "Първо"), ("last_fill", "Последно")],
    "by-company": [("company", "Фирма"), ("vehicles", "МПС"), ("fills", "Зареждания"), ("zero_fills", "С 0 L"),
                   ("liters", "Литри")],
    "by-day": [("day", "Дата"), ("fills", "Зареждания"), ("vehicles", "МПС"), ("zero_fills", "С 0 L"),
               ("liters", "Литри")],
    "anomalies": [("started_at", "Дата/час"), ("registration", "МПС"), ("card_number", "Карта"),
                  ("company", "Фирма"), ("liters", "Литри"), ("problem", "Проблем")],
}

_PROBLEMS = {"unknown_card": "непозната карта", "inactive_card": "спряна карта",
             "clock_suspect": "съмнителен час", "zero": "0 L – картата е приета, но няма поток"}


def period_bounds(date_from: date | None, date_to: date | None, tz: ZoneInfo):
    start = datetime.combine(date_from, dtime.min, tz).astimezone(timezone.utc) if date_from else None
    end = datetime.combine(date_to + timedelta(days=1), dtime.min, tz).astimezone(timezone.utc) if date_to else None
    return start, end


def search_condition(q: str):
    """Търсачката: всяка дума трябва да се намери в рег. №, номер на карта или фирма (без значение малки/главни)."""
    t = db.transactions
    conds = []
    for w in q.split():
        reg = normalize_registration(w)
        alts = [t.c.card_number.contains(w), t.c.company_name.ilike(f"%{w}%")]
        if reg:
            alts.append(t.c.registration.contains(reg))
        conds.append(or_(*alts))
    return and_(*conds) if conds else None


def _fetch(conn: Connection, start, end, company: str, q: str):
    t = db.transactions
    stmt = (select(t.c.started_at, t.c.card_number, t.c.registration, t.c.company_name, t.c.volume_ml, t.c.flags)
            .where(t.c.status != "calibration"))  # налято в еталонен съд, не в МПС
    if start:
        stmt = stmt.where(t.c.started_at >= start)
    if end:
        stmt = stmt.where(t.c.started_at < end)
    if company:
        stmt = stmt.where(t.c.company_name == company)
    if q.strip():
        stmt = stmt.where(search_condition(q))
    return conn.execute(stmt.order_by(t.c.started_at).limit(500_000)).all()


def build(conn: Connection, kind: str, date_from: date | None, date_to: date | None,
          company: str = "", q: str = "", tz: ZoneInfo = ZoneInfo("Europe/Sofia")) -> dict:
    if kind not in KINDS:
        raise KeyError(kind)
    rows = _fetch(conn, *period_bounds(date_from, date_to, tz), company, q)
    local = lambda dt: db.as_utc(dt).astimezone(tz)
    out: list[dict] = []

    if kind == "by-vehicle":
        g = defaultdict(lambda: {"cards": set(), "fills": 0, "zero_fills": 0, "ml": 0, "first": None, "last": None, "company": ""})
        for r in rows:
            a = g[r.registration or "(без МПС)"]
            a["cards"].add(r.card_number); a["fills"] += 1; a["ml"] += r.volume_ml
            a["zero_fills"] += r.volume_ml == 0; a["company"] = r.company_name or a["company"]
            a["first"] = a["first"] or r.started_at; a["last"] = r.started_at
        for reg, a in sorted(g.items(), key=lambda kv: -kv[1]["ml"]):
            out.append({"registration": reg, "company": a["company"], "cards": len(a["cards"]), "fills": a["fills"],
                        "zero_fills": a["zero_fills"], "liters": a["ml"] / 1000,
                        "avg_liters": round(a["ml"] / 1000 / max(1, a["fills"] - a["zero_fills"]), 3),
                        "first_fill": local(a["first"]).strftime("%Y-%m-%d %H:%M"),
                        "last_fill": local(a["last"]).strftime("%Y-%m-%d %H:%M")})

    elif kind == "by-company":
        g = defaultdict(lambda: {"vehicles": set(), "fills": 0, "zero_fills": 0, "ml": 0})
        for r in rows:
            a = g[r.company_name or "(без фирма)"]
            a["vehicles"].add(r.registration); a["fills"] += 1; a["ml"] += r.volume_ml; a["zero_fills"] += r.volume_ml == 0
        for name, a in sorted(g.items(), key=lambda kv: -kv[1]["ml"]):
            out.append({"company": name, "vehicles": len(a["vehicles"]), "fills": a["fills"],
                        "zero_fills": a["zero_fills"], "liters": a["ml"] / 1000})

    elif kind == "by-day":
        g = defaultdict(lambda: {"vehicles": set(), "fills": 0, "zero_fills": 0, "ml": 0})
        for r in rows:
            a = g[local(r.started_at).date().isoformat()]
            a["vehicles"].add(r.registration); a["fills"] += 1; a["ml"] += r.volume_ml; a["zero_fills"] += r.volume_ml == 0
        for day in sorted(g, reverse=True):
            a = g[day]
            out.append({"day": day, "fills": a["fills"], "vehicles": len(a["vehicles"]),
                        "zero_fills": a["zero_fills"], "liters": a["ml"] / 1000})

    else:  # anomalies
        for r in reversed(rows):
            flags = {f for f in r.flags.split(",") if f}
            probs = [_PROBLEMS[f] for f in sorted(flags & ANOMALY_FLAGS)]
            if r.volume_ml == 0:
                probs.append(_PROBLEMS["zero"])
            if probs:
                out.append({"started_at": local(r.started_at).strftime("%Y-%m-%d %H:%M:%S"),
                            "registration": r.registration, "card_number": r.card_number,
                            "company": r.company_name, "liters": r.volume_ml / 1000, "problem": "; ".join(probs)})

    total_ml = sum(r.volume_ml for r in rows)
    return {"kind": kind, "title": KINDS[kind], "columns": [{"key": k, "label": l} for k, l in COLUMNS[kind]],
            "rows": out, "totals": {"fills": len(rows), "liters": total_ml / 1000,
                                    "zero_fills": sum(1 for r in rows if r.volume_ml == 0)}}
