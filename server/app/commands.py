"""Команди към колонката (Wi-Fi: търсене, свързване, забравяне; връщане на данни от копие).

Колонката ги взима при следващата си синхронизация и връща резултат. Паролата за Wi-Fi стои в базата само докато
командата чака (най-много TTL) – щом има резултат или изтече времето, данните се изтриват. Не се показва никъде.
"""
import json
import uuid
from datetime import timedelta

from sqlalchemy import insert, select, update

from . import db

TTL = timedelta(minutes=10)
T = db.device_commands


def expire(conn, now) -> None:
    conn.execute(update(T).where(T.c.done_at.is_(None), T.c.created_at < now - TTL).values(
        done_at=now, ok=False, payload="", result=json.dumps({"error": "колонката не отговори до 10 минути"},
                                                             ensure_ascii=False)))


def waiting(conn, device_id: str):
    return conn.execute(select(T).where(T.c.device_id == device_id, T.c.done_at.is_(None))
                        .order_by(T.c.created_at)).mappings().all()


def add(conn, device_id: str, kind: str, data: dict, actor: str, now, target: str = "") -> str:
    cid = str(uuid.uuid4())
    conn.execute(insert(T).values(id=cid, device_id=device_id, kind=kind, target=target or data.get("ssid", ""),
                                  payload=json.dumps(data, ensure_ascii=False), created_by=actor, created_at=now))
    return cid


def sync(conn, device_id: str, results: list[dict], now) -> tuple[list[dict], list[str], bool]:
    """Приема резултатите -> (чакащи команди, потвърдени id, има ли скорошна работа)."""
    expire(conn, now)
    done = []
    for r in results:
        cid = str(r.get("id", ""))[:36]
        done.append(cid)  # потвърждава се и непознато, за да не се праща вечно
        body = {k: v for k, v in r.items() if k in ("error", "networks", "restart")}
        conn.execute(update(T).where(T.c.id == cid, T.c.device_id == device_id).values(
            done_at=now, ok=bool(r.get("ok")), payload="", result=json.dumps(body, ensure_ascii=False)[:20000]))
    cmds = [{"id": c["id"], "kind": c["kind"], "data": json.loads(c["payload"] or "{}")}
            for c in waiting(conn, device_id)]
    recent = conn.execute(select(T.c.id).where(T.c.device_id == device_id,
                                               T.c.created_at > now - timedelta(minutes=5)).limit(1)).first()
    return cmds, done, recent is not None


def overview(conn, device_id: str, now) -> dict:
    expire(conn, now)

    def view(c):
        if c is None:
            return None
        res = json.loads(c["result"] or "{}")
        at = db.as_utc(c["done_at"] or c["created_at"])
        return {"kind": c["kind"], "ssid": c["target"], "ok": c["ok"], "at": at.isoformat(), "error": res.get("error"), "restart": bool(res.get("restart")),
                "by": c["created_by"]}
    q = select(T).where(T.c.device_id == device_id)
    wait = waiting(conn, device_id)
    last = conn.execute(q.where(T.c.done_at.is_not(None)).order_by(T.c.done_at.desc()).limit(1)).mappings().first()
    scan = conn.execute(q.where(T.c.kind == "wifi_scan", T.c.ok.is_(True)).order_by(T.c.done_at.desc()).limit(1)).mappings().first()
    return {"pending": view(wait[0]) if wait else None, "last": view(last),
            "scan": {"at": db.as_utc(scan["done_at"]).isoformat(),
                     "networks": json.loads(scan["result"]).get("networks", [])} if scan else None}
