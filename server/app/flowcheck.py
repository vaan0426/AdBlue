"""Проверка на дебита: всяко ново зареждане се сравнява с обичайния дебит на същата колонка (медиана на
предишните зареждания). При спад се пише събитие в дневника „Нисък дебит“ с колко е и колко е обичайно."""
import json
import uuid
from statistics import median

from sqlalchemy import insert, select
from sqlalchemy.engine import Connection

from . import db

HISTORY = 50          # колко предишни зареждания влизат в „обичайния“ дебит
MIN_HISTORY = 10      # под толкова зареждания с измерен поток още няма статистика – без проверка
MIN_LITERS = 5.0      # малките доливания са неточни (пускане/спиране) – не се проверяват
MIN_FLOW_S = 30.0
WARN_RATIO = 0.75     # под 75 % от обичайния → предупреждение
ERROR_RATIO = 0.5     # под 50 % → грешка
_NS = uuid.UUID("6f1d3c2a-5b7e-4c1a-9d3e-adb1e0f10a00")


def lpm(volume_ml: int, flow_s: float | None) -> float | None:
    if not flow_s or flow_s < MIN_FLOW_S or volume_ml < MIN_LITERS * 1000:
        return None
    return volume_ml / 1000 / flow_s * 60


def check(conn: Connection, device_id: str, tx_ids: list[str], now) -> None:
    t = db.transactions
    for tid in tx_ids:
        r = conn.execute(select(t).where(t.c.id == tid)).first()
        if r is None or r.status == "calibration":
            continue
        cur = lpm(r.volume_ml, r.flow_s)
        if cur is None:
            continue
        prev = conn.execute(
            select(t.c.volume_ml, t.c.flow_s)
            .where(t.c.device_id == device_id, t.c.id != tid, t.c.started_at < r.started_at,
                   t.c.flow_s.is_not(None), t.c.flow_s >= MIN_FLOW_S, t.c.volume_ml >= MIN_LITERS * 1000,
                   t.c.status != "calibration")
            .order_by(t.c.started_at.desc()).limit(HISTORY)).all()
        if len(prev) < MIN_HISTORY:
            continue
        usual = median(p.volume_ml / 1000 / p.flow_s * 60 for p in prev)
        if usual <= 0 or cur >= usual * WARN_RATIO:
            continue
        eid = str(uuid.uuid5(_NS, tid))  # едно събитие на зареждане, и при повторно изпращане
        if conn.execute(select(db.device_events.c.id).where(db.device_events.c.id == eid)).first():
            continue
        data = {"lpm": round(cur, 1), "usual_lpm": round(usual, 1), "pct": round(cur / usual * 100),
                "samples": len(prev), "registration": r.registration, "card": r.card_number,
                "liters": r.volume_ml / 1000}
        conn.execute(insert(db.device_events).values(
            id=eid, device_id=device_id, at=r.ended_at or r.started_at, kind="low_flow",
            level="error" if cur < usual * ERROR_RATIO else "warn",
            data=json.dumps(data, ensure_ascii=False), received_at=now))
