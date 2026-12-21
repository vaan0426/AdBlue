"""Резервоар на колонката: обем, доливане и текущо ниво. Външни съдове до него.

Нивото = последното зададено ниво (или 0 преди първото доливане, ако ниво не е задавано)
         + доливанията и прелятото от външни съдове след него
         − всичко, отчетено от брояча на колонката и получено в централата след него.
Калибровъчните наливания също се изваждат – и те излизат от резервоара (ако се връщат обратно,
нивото се поправя със „Задай ниво“).

Външен съд (куб, варел): създава се пълен, със зададен обем. „Прелей в основния“ вади литрите от съда и ги
прибавя към резервоара; излят докрай, съдът се затваря и спира да се показва (остава в историята).
Обща наличност = резервоар + останалото във външните съдове.
"""
from datetime import datetime, timedelta

from sqlalchemy import and_, desc, func, insert, or_, select, update
from sqlalchemy.engine import Connection

from . import cardstore, db

KINDS = {"capacity": "Обем", "refill": "Доливане", "level": "Зададено ниво", "transfer": "Прелято от външен съд"}
USER_KINDS = ("capacity", "refill", "level")   # „transfer“ се записва само при преливане от съд
ADDS = ("refill", "transfer")                  # прибавят към нивото
VESSEL_KINDS = {"added": "Добавен", "transfer": "Прелято в основния", "removed": "Махнат"}
MAX_L = 100_000
MAX_NEW_VESSELS = 50   # наведнъж
MAX_OPEN_VESSELS = 200
EPS = 0.1              # под 100 ml остатък съдът се смята за излят (на екрана литрите са до 0,1)
AVG_DAYS = 14          # средният разход на ден се смята за последните 14 дни
LOW_PCT, WARN_PCT = 10, 25


def _iso(dt):
    dt = db.as_utc(dt)
    return dt.isoformat() if dt else None


def _last(conn: Connection, device_id: str, kind: str):
    t = db.tank_log
    return conn.execute(select(t).where(t.c.device_id == device_id, t.c.kind == kind)
                        .order_by(desc(t.c.at), desc(t.c.id)).limit(1)).mappings().first()


def vessels(conn: Connection, device_id: str) -> list[dict]:
    """Външните съдове, в които още има AdBlue (излетите и махнатите не се показват)."""
    v = db.tank_vessels
    rows = conn.execute(select(v).where(v.c.device_id == device_id, v.c.closed_at.is_(None))
                        .order_by(v.c.number)).mappings().all()
    return [{"id": r["id"], "number": r["number"], "capacity_l": r["capacity_l"], "level_l": round(r["level_l"], 1),
             "percent": round(r["level_l"] / r["capacity_l"] * 100, 1),
             "poured_l": round(r["capacity_l"] - r["level_l"], 1), "note": r["note"],
             "created_at": _iso(r["created_at"]), "created_by": r["created_by"]} for r in rows]


def summary(conn: Connection, device_id: str, now: datetime) -> dict:
    t, tx = db.tank_log, db.transactions
    cap_row, lvl = _last(conn, device_id, "capacity"), _last(conn, device_id, "level")
    capacity = cap_row["liters"] if cap_row else None
    q = select(func.coalesce(func.sum(t.c.liters), 0), func.min(t.c.at)).where(
        t.c.device_id == device_id, t.c.kind.in_(ADDS))
    if lvl:   # записаното след зададеното ниво; при еднакъв час решава поредността
        q = q.where(or_(t.c.at > lvl["at"], and_(t.c.at == lvl["at"], t.c.id > lvl["id"])))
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
    ves = vessels(conn, device_id)
    ves_l = float(conn.execute(select(func.coalesce(func.sum(db.tank_vessels.c.level_l), 0)).where(
        db.tank_vessels.c.device_id == device_id, db.tank_vessels.c.closed_at.is_(None))).scalar())
    # обща наличност: резервоарът (ако е под нулата – 0) + останалото във външните съдове
    total = None if level is None and not ves else max(level or 0, 0) + ves_l
    return {
        "capacity_l": capacity, "level_l": None if level is None else round(level, 1),
        "percent": None if pct is None else round(pct, 1), "state": state,
        "since": _iso(start), "dispensed_l": None if dispensed is None else round(dispensed, 1),
        "avg_daily_l": None if avg is None else round(avg, 1),
        "days_left": round(level / avg, 1) if level is not None and level > 0 and avg else None,
        "last_refill": {"at": _iso(ref["at"]), "liters": ref["liters"], "by": ref["created_by"]} if ref else None,
        "vessels": ves, "vessels_l": round(ves_l, 1), "total_l": None if total is None else round(total, 1),
        "total_days_left": round(total / avg, 1) if total and avg else None,
    }


def history(conn: Connection, device_id: str, limit: int = 10) -> list[dict]:
    t = db.tank_log
    rows = conn.execute(select(t).where(t.c.device_id == device_id)
                        .order_by(desc(t.c.at), desc(t.c.id)).limit(limit)).mappings().all()
    return [{"at": _iso(r["at"]), "kind": r["kind"], "title": KINDS.get(r["kind"], r["kind"]),
             "liters": r["liters"], "note": r["note"], "by": r["created_by"]} for r in rows]


def vessel_history(conn: Connection, device_id: str, limit: int = 12) -> list[dict]:
    """Последните действия със съдовете. Добавените наведнъж съдове са един ред (№3–№7)."""
    g, v = db.vessel_log, db.tank_vessels
    rows = conn.execute(select(g, v.c.number, v.c.capacity_l).join(v, g.c.vessel_id == v.c.id)
                        .where(g.c.device_id == device_id)
                        .order_by(desc(g.c.at), desc(g.c.id)).limit(limit * MAX_NEW_VESSELS)).mappings().all()
    out: list[dict] = []
    for r in rows:
        prev = out[-1] if out else None
        if (r["kind"] == "added" and prev and prev["kind"] == "added" and prev["_at"] == r["at"]
                and prev["capacity_l"] == r["capacity_l"] and prev["by"] == r["created_by"]):
            prev["count"] += 1
            prev["liters"] += r["liters"]
            prev["_first"] = r["number"]       # редовете идват от най-новия към най-стария
            continue
        if len(out) == limit:
            break
        out.append({"at": _iso(r["at"]), "kind": r["kind"], "title": VESSEL_KINDS.get(r["kind"], r["kind"]),
                    "capacity_l": r["capacity_l"], "liters": r["liters"], "note": r["note"], "by": r["created_by"],
                    "count": 1, "_at": r["at"], "_first": r["number"], "_last": r["number"]})
    for h in out:
        first, last = h.pop("_first"), h.pop("_last")
        h.pop("_at")
        h["vessel"] = f"№{first}" if first == last else f"№{first}–№{last}"
    return out


def full(conn: Connection, device_id: str, now: datetime) -> dict:
    """Всичко за страницата на колонката: ниво, съдове и последните действия."""
    return {**summary(conn, device_id, now), "history": history(conn, device_id),
            "vessel_history": vessel_history(conn, device_id)}


def add(conn: Connection, device_id: str, kind: str, liters: float, note: str, user: str, now: datetime) -> None:
    """Записва операция. ValueError с текст за потребителя при невалидна стойност."""
    if kind not in USER_KINDS:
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


# ---------------------------------------------------------------- външни съдове
def add_vessels(conn: Connection, device_id: str, capacity_l: float, count: int, note: str, user: str,
                now: datetime) -> list[int]:
    """Добавя един или няколко еднакви пълни съда. Връща номерата им."""
    if not 1 <= capacity_l <= MAX_L:
        raise ValueError(f"обемът на съда трябва да е от 1 до {MAX_L:,} L".replace(",", " "))
    if not 1 <= count <= MAX_NEW_VESSELS:
        raise ValueError(f"наведнъж може да се добавят от 1 до {MAX_NEW_VESSELS} съда")
    v, note = db.tank_vessels, note.strip()
    open_n = conn.execute(select(func.count()).select_from(v).where(
        v.c.device_id == device_id, v.c.closed_at.is_(None))).scalar()
    if open_n + count > MAX_OPEN_VESSELS:
        raise ValueError(f"твърде много съдове – най-много {MAX_OPEN_VESSELS} наведнъж към една колонка")
    last = conn.execute(select(func.coalesce(func.max(v.c.number), 0)).where(v.c.device_id == device_id)).scalar()
    numbers = list(range(last + 1, last + 1 + count))     # номерата не се повтарят – съдът се следи по номер
    for n in numbers:
        vid = conn.execute(insert(v).values(device_id=device_id, number=n, capacity_l=capacity_l, level_l=capacity_l,
                                            note=note, created_at=now, created_by=user)).inserted_primary_key[0]
        conn.execute(insert(db.vessel_log).values(vessel_id=vid, device_id=device_id, at=now, kind="added",
                                                  liters=capacity_l, note=note, created_by=user))
    cardstore.audit(conn, user, "vessel_add", {"device": device_id, "numbers": numbers, "capacity_l": capacity_l, "note": note})
    return numbers


def _open_vessel(conn: Connection, device_id: str, vessel_id: int):
    v = db.tank_vessels
    row = conn.execute(select(v).where(v.c.id == vessel_id, v.c.device_id == device_id)).mappings().first()
    if not row:
        raise LookupError("няма такъв съд")
    if row["closed_at"] is not None:
        raise ValueError(f"съд №{row['number']} вече е излят или махнат")
    return row


def transfer(conn: Connection, device_id: str, vessel_id: int, liters: float | None, note: str, user: str,
             now: datetime) -> dict:
    """Прелива от външен съд в резервоара. liters=None – целия съд. Излят докрай, съдът се затваря."""
    v, note = db.tank_vessels, note.strip()
    row = _open_vessel(conn, device_id, vessel_id)
    n, left = row["number"], row["level_l"]
    if liters is None or abs(liters - left) < EPS:
        liters = left
    if liters <= 0:
        raise ValueError("литрите трябва да са повече от 0")
    if liters > left:
        raise ValueError(f"в съд №{n} има само {left:g} L")
    cap = _last(conn, device_id, "capacity")
    if cap and liters > cap["liters"]:
        raise ValueError(f"преливането е повече от целия резервоар ({cap['liters']:g} L) – прелейте на части")
    rest = left - liters
    emptied = rest < EPS
    done = conn.execute(update(v).where(v.c.id == vessel_id, v.c.closed_at.is_(None), v.c.level_l == left).values(
        level_l=0 if emptied else rest, closed_at=now if emptied else None, closed_how="emptied" if emptied else None))
    if done.rowcount != 1:     # някой друг го е прелял в същия миг
        raise ValueError(f"съд №{n} току-що е променен – опитайте пак")
    conn.execute(insert(db.tank_log).values(device_id=device_id, at=now, kind="transfer", liters=liters,
                                            note=f"съд №{n}" + (f" – {note}" if note else ""), created_by=user))
    conn.execute(insert(db.vessel_log).values(vessel_id=vessel_id, device_id=device_id, at=now, kind="transfer",
                                              liters=liters, note=note, created_by=user))
    cardstore.audit(conn, user, "vessel_transfer", {"device": device_id, "number": n, "liters": liters,
                                                    "emptied": emptied, "note": note})
    return {"number": n, "liters": liters, "emptied": emptied}


def remove_vessel(conn: Connection, device_id: str, vessel_id: int, note: str, user: str, now: datetime) -> None:
    """Маха съд, без да прелива (сгрешен или изнесен). Резервоарът не се променя."""
    v, note = db.tank_vessels, note.strip()
    row = _open_vessel(conn, device_id, vessel_id)
    done = conn.execute(update(v).where(v.c.id == vessel_id, v.c.closed_at.is_(None))
                        .values(closed_at=now, closed_how="removed"))
    if done.rowcount != 1:
        raise ValueError(f"съд №{row['number']} току-що е променен – опитайте пак")
    conn.execute(insert(db.vessel_log).values(vessel_id=vessel_id, device_id=device_id, at=now, kind="removed",
                                              liters=row["level_l"], note=note, created_by=user))
    cardstore.audit(conn, user, "vessel_remove", {"device": device_id, "number": row["number"],
                                                  "liters": row["level_l"], "note": note})
