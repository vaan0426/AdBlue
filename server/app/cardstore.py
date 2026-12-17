"""Бизнес логика: карти (с ревизии за делта синхронизация) и зареждания."""
import json
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import insert, select, update
from sqlalchemy.engine import Connection

from . import db
from .normalize import normalize_card, normalize_registration


# ---------------------------------------------------------------- справочници
def get_or_create(conn: Connection, table, name: str) -> int | None:
    name = (name or "").strip()
    if not name:
        return None
    row = conn.execute(select(table.c.id).where(table.c.name == name)).first()
    if row:
        return row.id
    return conn.execute(insert(table).values(name=name).returning(table.c.id)).scalar_one()


def audit(conn: Connection, actor: str, action: str, detail: dict) -> None:
    conn.execute(insert(db.audit_log).values(
        at=db.utcnow(), actor=actor, action=action,
        detail=json.dumps(detail, ensure_ascii=False, default=str)))


# ---------------------------------------------------------------- карти
def current_rev(conn: Connection) -> int:
    return conn.execute(select(db.meta.c.value).where(db.meta.c.key == "card_rev")).scalar_one()


def next_rev(conn: Connection) -> int:
    # UPDATE ... RETURNING заключва реда -> ревизиите са строго нарастващи и при паралелни заявки.
    return conn.execute(
        update(db.meta).where(db.meta.c.key == "card_rev")
        .values(value=db.meta.c.value + 1).returning(db.meta.c.value)
    ).scalar_one()


def upsert_card(conn: Connection, *, card_number: str, registration: str, company: str,
                active: bool, note: str = "", actor: str, legacy_number: str | None = None,
                kind: str | None = None) -> str:
    """Създава/обновява карта. Връща 'created' | 'updated' | 'unchanged'.
    kind=None запазва досегашния вид (вносът от стария портал не превръща калибровъчна карта в МПС)."""
    card = normalize_card(card_number)
    reg = normalize_registration(registration)
    if not reg:
        raise ValueError("липсва регистрационен номер")
    if kind is not None and kind not in db.CARD_KINDS:
        raise ValueError(f"невалиден вид карта: {kind}")
    company_id = get_or_create(conn, db.companies, company)
    note = (note or "").strip()

    old = conn.execute(select(db.cards).where(db.cards.c.card_number == card)).mappings().first()
    kind = kind or (old["kind"] if old is not None else "vehicle")
    if kind == "calibration" and not note:
        raise ValueError("за калибровъчна карта попълнете в „Бележка“ името на човека, който калибрира")
    new_vals = {"registration": reg, "company_id": company_id, "active": bool(active), "note": note, "kind": kind}
    if old is not None:
        if legacy_number is None:
            legacy_number = old["legacy_number"]
        if all(old[k] == v for k, v in new_vals.items()) and old["legacy_number"] == legacy_number:
            return "unchanged"

    vals = {**new_vals, "legacy_number": legacy_number, "rev": next_rev(conn),
            "updated_at": db.utcnow(), "updated_by": actor}
    if old is None:
        conn.execute(insert(db.cards).values(card_number=card, **vals))
        result = "created"
    else:
        conn.execute(update(db.cards).where(db.cards.c.card_number == card).values(**vals))
        result = "updated"
    audit(conn, actor, f"card_{result}", {"card": card, **new_vals, "company": company})
    return result


def cards_delta(conn: Connection, since_rev: int) -> dict:
    """Промени в картите след since_rev.

    full=True  -> колонката заменя целия си списък с 'upsert'.
    full=False -> добавя/обновява 'upsert' и изтрива 'remove'.
    Картите никога не се трият физически – деактивират се, за да стигне промяната до колонките.
    """
    rev = current_rev(conn)
    full = since_rev <= 0 or since_rev > rev  # 0 = първи старт; > rev = сървърът е възстановяван
    q = (select(db.cards.c.card_number, db.cards.c.registration, db.cards.c.active,
                db.cards.c.kind, db.cards.c.note, db.companies.c.name.label("company"))
         .select_from(db.cards.outerjoin(db.companies, db.cards.c.company_id == db.companies.c.id)))
    if full:
        q = q.where(db.cards.c.active.is_(True))
    else:
        q = q.where(db.cards.c.rev > since_rev)
    upsert, remove = [], []
    for r in conn.execute(q.order_by(db.cards.c.card_number)):
        if r.active:
            item = {"card": r.card_number, "registration": r.registration, "company": r.company or ""}
            if r.kind == "calibration":
                item.update(kind="calibration", name=r.note or r.registration)
            upsert.append(item)
        else:
            remove.append(r.card_number)
    return {"rev": rev, "full": full, "upsert": upsert, "remove": remove}


# ---------------------------------------------------------------- зареждания
Flag = Annotated[str, Field(max_length=40)]


class TxIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: UUID
    card: str = Field(min_length=1, max_length=40)
    registration: str = Field("", max_length=20)
    started_at: AwareDatetime
    ended_at: AwareDatetime | None = None
    liters: float = Field(ge=0, le=1000)
    pulses: int | None = Field(None, ge=0)
    pulses_per_liter: float | None = Field(None, gt=0, le=10000)
    flow_s: float | None = Field(None, ge=0, le=86400)
    stop_reason: str = Field("", max_length=40)
    flags: list[Flag] = Field(default_factory=list, max_length=20)
    status: str = Field("completed", max_length=20)


def _first_error(e: ValidationError) -> str:
    err = e.errors()[0]
    return f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}"


def store_transactions(conn: Connection, device: dict | None, items: list, now: datetime,
                       site_id: int | None = None) -> tuple[list[str], list[dict]]:
    """Записва зареждания идемпотентно (по UUID). Връща (приети ID, отхвърлени)."""
    accepted, rejected = [], []
    for raw in items:
        raw_id = str(raw.get("id", "")) if isinstance(raw, dict) else ""
        try:
            t = TxIn.model_validate(raw)
            card = normalize_card(t.card)
        except ValidationError as e:
            rejected.append({"id": raw_id, "error": _first_error(e)})
            continue
        except ValueError as e:
            rejected.append({"id": raw_id, "error": str(e)})
            continue

        tid = str(t.id)
        if conn.execute(select(db.transactions.c.id).where(db.transactions.c.id == tid)).first():
            accepted.append(tid)  # вече е получено – повторно изпращане след прекъсната връзка
            continue

        crow = conn.execute(
            select(db.cards.c.registration, db.cards.c.active, db.companies.c.name)
            .select_from(db.cards.outerjoin(db.companies, db.cards.c.company_id == db.companies.c.id))
            .where(db.cards.c.card_number == card)
        ).first()
        flags = list(dict.fromkeys(f.strip() for f in t.flags if f.strip()))
        if crow is None:
            flags.append("unknown_card")
        elif not crow.active:
            flags.append("inactive_card")
        started = t.started_at.astimezone(timezone.utc)
        if started > now + timedelta(minutes=10) or started.year < 2020:
            flags.append("clock_suspect")

        conn.execute(insert(db.transactions).values(
            id=tid,
            device_id=device["id"] if device else None,
            site_id=device["site_id"] if device else site_id,
            card_number=card,
            registration=normalize_registration(t.registration) or (crow.registration if crow else ""),
            company_name=(crow.name or "") if crow else "",
            started_at=started,
            ended_at=t.ended_at.astimezone(timezone.utc) if t.ended_at else None,
            volume_ml=round(t.liters * 1000),
            pulses=t.pulses,
            pulses_per_liter=t.pulses_per_liter,
            flow_s=t.flow_s,
            stop_reason=t.stop_reason,
            flags=",".join(flags)[:400],
            status=t.status,
            received_at=now,
        ))
        accepted.append(tid)
    return accepted, rejected
