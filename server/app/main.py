"""AdBlue централна система – HTTP API + уеб интерфейс."""
import csv
import hashlib
import io
import json
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, insert, or_, select, text, update

from . import VERSION, backups, cardstore, commands, db, events, flowcheck, reports, security, tanks
from .config import Settings, load_settings
from .normalize import normalize_card, normalize_registration

STATIC_DIR = Path(__file__).parent / "static"
COOKIE = "adb_session"
LOGIN_WINDOW_S, LOGIN_MAX_FAILS = 300, 10


class SyncIn(BaseModel):
    cards_rev: int = Field(0, ge=0)
    sw_version: str = Field("", max_length=50)
    transactions: list[dict] = Field(default_factory=list, max_length=500)
    status: dict = Field(default_factory=dict)
    events: list[dict] = Field(default_factory=list, max_length=500)
    command_results: list[dict] = Field(default_factory=list, max_length=20)
    backup_hash: str = Field("", max_length=64)
    backup: dict | None = None


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


class CardIn(BaseModel):
    card_number: str = Field(min_length=1, max_length=40)
    registration: str = Field(min_length=1, max_length=20)
    company: str = Field("", max_length=200)
    active: bool = True
    note: str = Field("", max_length=500)
    kind: str = Field("vehicle", pattern="^(vehicle|calibration)$")


class ApiClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


ROLES = ("admin", "user", "viewer")  # администратор | обикновен (карти за МПС) | само преглед
USERNAME_RE = r"^[A-Za-z0-9._\-@]{3,50}$"


class UserIn(BaseModel):
    username: str = Field(pattern=USERNAME_RE)
    password: str = Field(min_length=8, max_length=200)
    role: str = Field(pattern="^(admin|user|viewer)$")


class UserUpdateIn(BaseModel):
    role: str | None = Field(None, pattern="^(admin|user|viewer)$")
    active: bool | None = None
    password: str | None = Field(None, min_length=8, max_length=200)


class PasswordChangeIn(BaseModel):
    old_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)


SYNC_CHOICES =(30, 60, 120, 300, 600, 900, 1800, 3600)  # колко често колонката се обажда (секунди)


class SyncIntervalIn(BaseModel):
    seconds: int


class WifiIn(BaseModel):
    ssid: str = Field(min_length=1, max_length=32)
    password: str = Field("", max_length=63)


class RestoreIn(BaseModel):
    backup_id: str = Field(min_length=1, max_length=36)


class TankIn(BaseModel):
    kind: str = Field(pattern="^(capacity|refill|level)$")
    liters: float = Field(ge=0, le=tanks.MAX_L)
    note: str = Field("", max_length=300)


class VesselsIn(BaseModel):
    capacity_l: float = Field(gt=0, le=tanks.MAX_L)
    count: int = Field(1, ge=1, le=tanks.MAX_NEW_VESSELS)
    note: str = Field("", max_length=300)


class VesselTransferIn(BaseModel):
    liters: float | None = Field(None, gt=0, le=tanks.MAX_L)   # без литри – целият съд
    note: str = Field("", max_length=300)


class VesselRemoveIn(BaseModel):
    note: str = Field("", max_length=300)


class RemoteOpenIn(BaseModel):
    password: str = Field(min_length=1, max_length=200)  # повторно въвеждане – защита при оставен отворен браузър
    hours: int = Field(2, ge=1, le=4)


def remote_events(device_id: str, old: dict, new: dict) -> list[tuple[str, dict]]:
    """Събития за дневника по това, което колонката докладва за отдалечения достъп."""
    o, n = old.get("remote") or {}, new.get("remote") or {}
    ev = []
    if n.get("active") and not o.get("active"):
        ev.append(("remote_device_opened", {"device": device_id}))
    if o.get("active") and not n.get("active"):
        ev.append(("remote_device_closed", {"device": device_id}))
    if int(n.get("ssh_sessions") or 0) > int(o.get("ssh_sessions") or 0):
        ev.append(("remote_login", {"device": device_id, "ssh_sessions": n.get("ssh_sessions"),
                                    "from": n.get("ssh_from", [])}))
    if n.get("error") and n.get("error") != o.get("error"):
        ev.append(("remote_device_error", {"device": device_id, "error": n.get("error")}))
    return ev


# чакане без поток в края на зареждане (flow_end_s 10 s + settle_s 3 s) – за приблизителния дебит на старите записи
FLOW_TAIL_S = 13


def iso(dt):
    dt = db.as_utc(dt)
    return dt.isoformat() if dt else None


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    engine = db.make_engine(settings.database_url)
    db.init_db(engine)
    tz = ZoneInfo(settings.display_tz)
    failed_logins: dict[str, list[float]] = {}

    app = FastAPI(title="AdBlue Централа – API", version=VERSION, docs_url="/api/docs", redoc_url=None,
                  openapi_url="/api/openapi.json",
                  description="Външно API (само четене). Удостоверяване: заглавие `X-API-Key: <ключ>`. "
                              "Ключ се издава от администратора в уеб системата, раздел **API**.\n\n"
                              "Зареждания за период и фирма: `GET /api/v1/transactions?date_from=2026-12-01"
                              "&date_to=2026-12-31&company=Транспрес Грийн`. Филтри: `registration`, `card_number`. "
                              "Страниране: ако `has_more` е true, повторете с `since_seq=<next_seq>`.")
    app.state.engine = engine

    def public_openapi():
        # В документацията се показват само външното API и протоколът на колонката, не админ частта.
        if app.openapi_schema is None:
            from fastapi.openapi.utils import get_openapi
            schema = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
            schema["paths"] = {p: v for p, v in schema["paths"].items() if p.startswith(("/api/v1/", "/api/device/"))}
            schema.setdefault("components", {})["securitySchemes"] = {
                "ApiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key"}}
            schema["security"] = [{"ApiKey": []}]
            app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = public_openapi
    app.add_middleware(GZipMiddleware, minimum_size=800)  # пести SIM трафик при пълен списък с карти

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        if not request.url.path.startswith("/api/docs"):  # Swagger UI зарежда скриптове от CDN
            resp.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    # ------------------------------------------------------------ удостоверяване
    def device_auth(request: Request) -> dict:
        h = request.headers.get("authorization", "")
        if not h.lower().startswith("bearer "):
            raise HTTPException(401, "липсва ключ на колонката")
        with engine.connect() as c:
            row = c.execute(select(db.devices).where(
                db.devices.c.key_hash == security.token_hash(h[7:].strip()),
                db.devices.c.active.is_(True))).mappings().first()
        if row is None:
            raise HTTPException(401, "невалиден ключ на колонката")
        return dict(row)

    def current_user(request: Request) -> dict:
        tok = request.cookies.get(COOKIE)
        if not tok:
            raise HTTPException(401, "не сте влезли")
        with engine.connect() as c:
            row = c.execute(
                select(db.users.c.id, db.users.c.username, db.users.c.role, db.sessions.c.expires_at)
                .join(db.sessions, db.sessions.c.user_id == db.users.c.id)
                .where(db.sessions.c.token_hash == security.token_hash(tok), db.users.c.active.is_(True))
            ).mappings().first()
        if row is None or db.as_utc(row["expires_at"]) < db.utcnow():
            raise HTTPException(401, "сесията е изтекла")
        return dict(row)

    def card_editor(user: dict = Depends(current_user)) -> dict:
        if user["role"] not in ("admin", "user"):
            raise HTTPException(403, "нямате права за промяна")
        return user

    def admin_user(user: dict = Depends(current_user)) -> dict:
        if user["role"] != "admin":
            raise HTTPException(403, "нямате права за промяна")
        return user

    def sync_interval(conn) -> int:
        """Задава се от уеб системата (meta.sync_interval_s); иначе от SYNC_INTERVAL_S."""
        v = conn.execute(select(db.meta.c.value).where(db.meta.c.key == "sync_interval_s")).scalar()
        return int(v) if v else settings.sync_interval_s

    # ------------------------------------------------------------ колонка
    @app.post("/api/device/v1/sync", tags=["Колонка"],
              summary="Синхронизация на колонката (Authorization: Bearer <ключ на колонката>)")
    def device_sync(body: SyncIn, device: dict = Depends(device_auth)):
        now = db.utcnow()
        try:
            old_status = json.loads(device["last_status"]) if device.get("last_status") else {}
        except ValueError:
            old_status = {}
        until = db.as_utc(device.get("remote_until"))
        with engine.begin() as conn:
            accepted, rejected = cardstore.store_transactions(conn, device, body.transactions, now)
            delta = cardstore.cards_delta(conn, body.cards_rev)
            conn.execute(update(db.devices).where(db.devices.c.id == device["id"]).values(
                last_seen_at=now, sw_version=body.sw_version, last_cards_rev=body.cards_rev,
                last_status=json.dumps(body.status, ensure_ascii=False, default=str)[:8000]))
            for action, detail in remote_events(device["id"], old_status, body.status):
                cardstore.audit(conn, f"колонка {device['id']}", action, detail)
            events.store_events(conn, device["id"], body.events, now)
            flowcheck.check(conn, device["id"], accepted, now)
            next_sync = sync_interval(conn)
            if until and until > now:  # докато е разрешен отдалечен достъп – обаждане поне всяка минута,
                next_sync = min(next_sync, 60)  # за да се затвори бързо при „Затвори“
            cmds, cmds_done, busy = commands.sync(conn, device["id"], body.command_results, now)
            want = backups.sync(conn, device["id"], body.backup_hash, body.backup, now)
            if busy:  # някой настройва мрежите в момента – по-бърз отговор
                next_sync = min(next_sync, 15)
        return {"server_time": now.isoformat(), "accepted": accepted, "rejected": rejected,
                "cards": delta, "next_sync_s": next_sync, "events_ok": True,
                "commands": cmds, "commands_done": cmds_done, "backup_want": want,
                "remote_until": until.isoformat() if until and until > now else None}

    # ------------------------------------------------------------ вход
    @app.post("/api/admin/login")
    def login(body: LoginIn, request: Request, response: Response):
        ip = request.client.host if request.client else "?"
        now_s = time.monotonic()
        recent = [t for t in failed_logins.get(ip, []) if now_s - t < LOGIN_WINDOW_S]
        failed_logins[ip] = recent
        if len(recent) >= LOGIN_MAX_FAILS:
            raise HTTPException(429, "твърде много опити, изчакайте 5 минути")
        with engine.begin() as conn:
            u = conn.execute(select(db.users).where(
                db.users.c.username == body.username.strip(), db.users.c.active.is_(True))).mappings().first()
            if u is None or not security.verify_password(body.password, u["password_hash"]):
                recent.append(now_s)
                raise HTTPException(401, "грешно име или парола")
            tok = security.new_token()
            now = db.utcnow()
            conn.execute(delete(db.sessions).where(db.sessions.c.expires_at < now))
            conn.execute(insert(db.sessions).values(
                token_hash=security.token_hash(tok), user_id=u["id"],
                expires_at=now + timedelta(hours=settings.session_hours)))
        failed_logins.pop(ip, None)
        response.set_cookie(COOKIE, tok, httponly=True, secure=settings.cookie_secure, samesite="strict",
                            max_age=settings.session_hours * 3600, path="/")
        return {"username": u["username"], "role": u["role"]}

    @app.post("/api/admin/logout")
    def logout(request: Request, response: Response):
        tok = request.cookies.get(COOKIE)
        if tok:
            with engine.begin() as conn:
                conn.execute(delete(db.sessions).where(db.sessions.c.token_hash == security.token_hash(tok)))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/admin/me")
    def me(user: dict = Depends(current_user)):
        return {"username": user["username"], "role": user["role"]}

    # ------------------------------------------------------------ карти
    @app.get("/api/admin/companies")
    def list_companies(user: dict = Depends(current_user)):
        with engine.connect() as c:
            return [r.name for r in c.execute(select(db.companies.c.name).order_by(db.companies.c.name))]

    @app.get("/api/admin/cards")
    def list_cards(q: str = "", company: str = "", active: str = "all", user: dict = Depends(current_user)):
        last_fill = (select(db.transactions.c.card_number, func.max(db.transactions.c.started_at).label("last_fill"))
                     .group_by(db.transactions.c.card_number).subquery())
        stmt = (select(db.cards.c.card_number, db.cards.c.registration, db.companies.c.name.label("company"),
                       db.cards.c.active, db.cards.c.note, db.cards.c.kind, db.cards.c.legacy_number,
                       db.cards.c.updated_at, db.cards.c.updated_by, last_fill.c.last_fill)
                .select_from(db.cards
                             .outerjoin(db.companies, db.cards.c.company_id == db.companies.c.id)
                             .outerjoin(last_fill, last_fill.c.card_number == db.cards.c.card_number)))
        if q.strip():
            conds = [db.cards.c.registration.contains(normalize_registration(q)),
                     db.cards.c.card_number.contains(q.strip())]
            try:
                conds.append(db.cards.c.card_number == normalize_card(q))
            except ValueError:
                pass
            stmt = stmt.where(or_(*conds))
        if company:
            stmt = stmt.where(db.companies.c.name == company)
        if active in ("yes", "no"):
            stmt = stmt.where(db.cards.c.active.is_(active == "yes"))
        stmt = stmt.order_by(db.companies.c.name, db.cards.c.registration)
        with engine.connect() as c:
            return [{**dict(r), "updated_at": iso(r.updated_at), "last_fill": iso(r.last_fill)}
                    for r in c.execute(stmt).mappings()]

    @app.put("/api/admin/cards")
    def save_card(body: CardIn, user: dict = Depends(card_editor)):
        try:
            with engine.begin() as conn:
                if user["role"] != "admin":  # обикновен потребител: само карти за МПС
                    old = conn.execute(select(db.cards.c.kind).where(
                        db.cards.c.card_number == normalize_card(body.card_number))).scalar()
                    if body.kind == "calibration" or old == "calibration":
                        raise HTTPException(403, "калибровъчни карти се създават и променят само от администратор")
                result = cardstore.upsert_card(
                    conn, card_number=body.card_number, registration=body.registration,
                    company=body.company, active=body.active, note=body.note, kind=body.kind,
                    actor=user["username"])
        except ValueError as e:
            raise HTTPException(422, str(e))
        return {"result": result, "card_number": normalize_card(body.card_number)}

    # ------------------------------------------------------------ зареждания
    def tx_query(date_from: date | None, date_to: date | None, q: str, company: str):
        t = db.transactions
        stmt = (select(t, db.sites.c.name.label("site"), db.devices.c.name.label("device"))
                .select_from(t.outerjoin(db.sites, t.c.site_id == db.sites.c.id)
                             .outerjoin(db.devices, t.c.device_id == db.devices.c.id)))
        if date_from:
            stmt = stmt.where(t.c.started_at >= datetime.combine(date_from, dtime.min, tz).astimezone(timezone.utc))
        if date_to:
            end = datetime.combine(date_to + timedelta(days=1), dtime.min, tz).astimezone(timezone.utc)
            stmt = stmt.where(t.c.started_at < end)
        if q.strip():
            stmt = stmt.where(reports.search_condition(q))
        if company:
            stmt = stmt.where(t.c.company_name == company)
        return stmt.order_by(t.c.started_at.desc())

    def tx_row(r) -> dict:
        return {"id": r.id, "started_at": iso(r.started_at), "ended_at": iso(r.ended_at),
                "site": r.site or "", "device": r.device or "", "card_number": r.card_number,
                "registration": r.registration, "company": r.company_name,
                "liters": r.volume_ml / 1000, "stop_reason": r.stop_reason,
                "flags": [f for f in r.flags.split(",") if f], "status": r.status, **avg_flow(r)}

    def avg_flow(r) -> dict:
        """Среден дебит L/min. Точен – по времето на реалния поток (flow_s от колонката). За по-старите
        записи – приблизително: от начало до край, без чакането накрая (flow_end_s + settle_s)."""
        if not r.volume_ml:
            return {"avg_lpm": None, "avg_lpm_approx": False}
        if r.flow_s and r.flow_s >= 3:
            return {"avg_lpm": round(r.volume_ml / 1000 / r.flow_s * 60, 1), "avg_lpm_approx": False}
        if r.ended_at and r.device_id:
            secs = (db.as_utc(r.ended_at) - db.as_utc(r.started_at)).total_seconds() - FLOW_TAIL_S
            if secs >= 3:
                return {"avg_lpm": round(r.volume_ml / 1000 / secs * 60, 1), "avg_lpm_approx": True}
        return {"avg_lpm": None, "avg_lpm_approx": False}

    @app.get("/api/admin/transactions")
    def list_transactions(date_from: date | None = None, date_to: date | None = None, q: str = "",
                          company: str = "", limit: int = Query(1000, ge=1, le=10000),
                          user: dict = Depends(current_user)):
        stmt = tx_query(date_from, date_to, q, company)
        sub = stmt.order_by(None).subquery()
        with engine.connect() as c:
            totals = c.execute(select(func.count(), func.coalesce(func.sum(sub.c.volume_ml), 0))).one()
            rows = [tx_row(r) for r in c.execute(stmt.limit(limit))]
        return {"total_count": totals[0], "total_liters": totals[1] / 1000, "rows": rows}

    @app.get("/api/admin/transactions.csv")
    def export_csv(date_from: date | None = None, date_to: date | None = None, q: str = "",
                   company: str = "", user: dict = Depends(current_user)):
        """Същият формат като стария Export_adblue: разделител ';', всичко в кавички."""
        with engine.connect() as c:
            rows = c.execute(tx_query(date_from, date_to, q, company).limit(200_000)).all()
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_ALL, lineterminator="\n")
        w.writerow(["Дата/час", "Обект", "Количество", "Карта", "Машина", "Водач", "Фирма"])
        for r in rows:
            w.writerow([db.as_utc(r.started_at).astimezone(tz).strftime("%Y-%m-%d %H:%M:%S"), r.site or "",
                        f"{r.volume_ml / 1000:.3f}", r.card_number, r.registration, "", r.company_name])
        name = f"Export_adblue_{date_from or 'all'}_{date_to or 'all'}.csv"
        return StreamingResponse(iter(["﻿" + buf.getvalue()]), media_type="text/csv; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # ------------------------------------------------------------ справки (уеб)
    def report_csv(rep: dict, filename: str) -> StreamingResponse:
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_ALL, lineterminator="\n")
        w.writerow([c["label"] for c in rep["columns"]])
        for r in rep["rows"]:
            w.writerow([(f"{r[c['key']]:.3f}".replace(".", ",") if isinstance(r[c["key"]], float) else r[c["key"]])
                        for c in rep["columns"]])
        return StreamingResponse(iter(["﻿" + buf.getvalue()]), media_type="text/csv; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    def run_report(kind, date_from, date_to, company, q):
        try:
            with engine.connect() as c:
                return reports.build(c, kind, date_from, date_to, company, q, tz)
        except KeyError:
            raise HTTPException(404, f"няма справка '{kind}'; налични: {', '.join(reports.KINDS)}")

    @app.get("/api/admin/dashboard")
    def admin_dashboard(company: str = "", q: str = "", day: date | None = None,
                        date_from: date | None = None, date_to: date | None = None,
                        user: dict = Depends(current_user)):
        """Начален панел: днес, седмицата и месецът по дни и по фирми (без калибровъчни наливания)."""
        today = day or datetime.now(tz).date()
        with engine.connect() as c:
            return {"date": today.isoformat(), **reports.dashboard(c, today, company, q, tz, date_from, date_to)}

    @app.get("/api/admin/reports")
    def list_reports(user: dict = Depends(current_user)):
        return [{"kind": k, "title": v} for k, v in reports.KINDS.items()]

    # .csv трябва да е преди /{kind}, иначе {kind} хваща "by-day.csv"
    @app.get("/api/admin/reports/{kind}.csv")
    def admin_report_csv(kind: str, date_from: date | None = None, date_to: date | None = None,
                         company: str = "", q: str = "", user: dict = Depends(current_user)):
        rep = run_report(kind, date_from, date_to, company, q)
        return report_csv(rep, f"spravka_{kind}_{date_from or 'all'}_{date_to or 'all'}.csv")

    @app.get("/api/admin/reports/{kind}")
    def admin_report(kind: str, date_from: date | None = None, date_to: date | None = None,
                     company: str = "", q: str = "", user: dict = Depends(current_user)):
        return run_report(kind, date_from, date_to, company, q)

    # ------------------------------------------------------------ външно API v1
    def api_client(request: Request) -> dict:
        key = request.headers.get("x-api-key", "").strip()
        if not key:
            raise HTTPException(401, "липсва X-API-Key")
        with engine.begin() as c:
            row = c.execute(select(db.api_clients).where(
                db.api_clients.c.key_hash == security.token_hash(key),
                db.api_clients.c.active.is_(True))).mappings().first()
            if row is None:
                raise HTTPException(401, "невалиден API ключ")
            c.execute(update(db.api_clients).where(db.api_clients.c.id == row["id"])
                      .values(last_used_at=db.utcnow()))
        return dict(row)

    def ext_tx(r) -> dict:
        return {"seq": r.seq, "id": r.id, "started_at": iso(r.started_at), "ended_at": iso(r.ended_at),
                "received_at": iso(r.received_at), "site": r.site or "", "device_id": r.device_id,
                "card_number": r.card_number, "registration": r.registration, "company": r.company_name,
                "liters": r.volume_ml / 1000, "pulses": r.pulses, "stop_reason": r.stop_reason,
                "flags": [f for f in r.flags.split(",") if f], "status": r.status}

    @app.get("/api/v1/transactions", tags=["Външно API"],
             summary="Зареждания – инкрементално (since_seq) или за период")
    def v1_transactions(since_seq: int = Query(0, ge=0, description="Върни записи с seq > since_seq. "
                                               "Подайте next_seq от предишния отговор."),
                        date_from: date | None = Query(None, description="По дата на зареждане (българско време)"),
                        date_to: date | None = Query(None, description="Включително (българско време)"),
                        company: str = Query("", description="Точно име на фирмата, напр. „Транспрес Грийн“"),
                        registration: str = Query("", description="Рег. номер на МПС, напр. CB1234AB"),
                        card_number: str = Query("", description="Номер на карта (10 цифри, напр. 0001234567)"),
                        limit: int = Query(1000, ge=1, le=5000), client: dict = Depends(api_client)):
        """Препоръчителна интеграция: на всеки N минути викайте с последния `next_seq`.
        Получавате и закъснели зареждания (колонката е била без връзка), защото `seq` е по реда на получаване."""
        t = db.transactions
        stmt = (select(t, db.sites.c.name.label("site"))
                .select_from(t.outerjoin(db.sites, t.c.site_id == db.sites.c.id))
                .where(t.c.seq > since_seq,
                       # 30 s буфер: запис с по-малък seq, чиято транзакция още не е потвърдена, не се прескача
                       t.c.received_at < db.utcnow() - timedelta(seconds=30)))
        start, end = reports.period_bounds(date_from, date_to, tz)
        if start:
            stmt = stmt.where(t.c.started_at >= start)
        if end:
            stmt = stmt.where(t.c.started_at < end)
        if company:
            stmt = stmt.where(t.c.company_name == company)
        if registration:
            stmt = stmt.where(t.c.registration == normalize_registration(registration))
        if card_number:
            try:
                stmt = stmt.where(t.c.card_number == normalize_card(card_number))
            except ValueError as e:
                raise HTTPException(422, f"card_number: {e}")
        with engine.connect() as c:
            rows = c.execute(stmt.order_by(t.c.seq).limit(limit + 1)).all()
        has_more = len(rows) > limit
        items = [ext_tx(r) for r in rows[:limit]]
        return {"items": items, "next_seq": items[-1]["seq"] if items else since_seq, "has_more": has_more}

    @app.get("/api/v1/cards", tags=["Външно API"], summary="Карти с МПС и фирма")
    def v1_cards(active: bool | None = None, company: str = "", client: dict = Depends(api_client)):
        stmt = (select(db.cards.c.card_number, db.cards.c.registration, db.companies.c.name.label("company"),
                       db.cards.c.active, db.cards.c.kind, db.cards.c.updated_at)
                .select_from(db.cards.outerjoin(db.companies, db.cards.c.company_id == db.companies.c.id)))
        if active is not None:
            stmt = stmt.where(db.cards.c.active.is_(active))
        if company:
            stmt = stmt.where(db.companies.c.name == company)
        with engine.connect() as c:
            return [{"card_number": r.card_number, "registration": r.registration, "company": r.company or "",
                     "active": r.active, "kind": r.kind, "updated_at": iso(r.updated_at)}
                    for r in c.execute(stmt.order_by(db.cards.c.card_number))]

    @app.get("/api/v1/reports/{kind}", tags=["Външно API"],
             summary="Справка: by-vehicle | by-company | by-day | anomalies")
    def v1_report(kind: str, date_from: date | None = None, date_to: date | None = None, company: str = "",
                  client: dict = Depends(api_client)):
        return run_report(kind, date_from, date_to, company, "")

    # ------------------------------------------------------------ API ключове (администратор)
    @app.get("/api/admin/api-clients")
    def list_api_clients(user: dict = Depends(admin_user)):
        with engine.connect() as c:
            return [{"id": r.id, "name": r.name, "active": r.active, "last_used_at": iso(r.last_used_at)}
                    for r in c.execute(select(db.api_clients).order_by(db.api_clients.c.name))]

    @app.post("/api/admin/api-clients")
    def create_api_client(body: ApiClientIn, user: dict = Depends(admin_user)):
        """Нов ключ. Стойността се връща САМО сега – в базата се пази само хеш."""
        key = security.new_token()
        name = body.name.strip()
        base = "".join(ch if ch.isascii() and ch.isalnum() else "-" for ch in name.lower()).strip("-")[:40] or "client"
        with engine.begin() as c:
            cid, n = base, 1
            while c.execute(select(db.api_clients.c.id).where(db.api_clients.c.id == cid)).first():
                n += 1
                cid = f"{base}-{n}"
            c.execute(insert(db.api_clients).values(id=cid, name=name, key_hash=security.token_hash(key), active=True))
            cardstore.audit(c, user["username"], "api_client_created", {"id": cid, "name": name})
        return {"id": cid, "name": name, "api_key": key}

    @app.post("/api/admin/api-clients/{cid}/revoke")
    def revoke_api_client(cid: str, user: dict = Depends(admin_user)):
        with engine.begin() as c:
            n = c.execute(update(db.api_clients).where(db.api_clients.c.id == cid).values(active=False)).rowcount
            if not n:
                raise HTTPException(404, "няма такъв ключ")
            cardstore.audit(c, user["username"], "api_client_revoked", {"id": cid})
        return {"id": cid, "active": False}

    # ------------------------------------------------------------ потребители
    @app.get("/api/admin/users")
    def list_users(user: dict = Depends(admin_user)):
        u = db.users
        with engine.connect() as c:
            return [{"id": r.id, "username": r.username, "role": r.role, "active": r.active}
                    for r in c.execute(select(u.c.id, u.c.username, u.c.role, u.c.active).order_by(u.c.username))]

    @app.post("/api/admin/users")
    def create_user(body: UserIn, user: dict = Depends(admin_user)):
        with engine.begin() as c:
            if c.execute(select(db.users.c.id).where(func.lower(db.users.c.username) == body.username.lower())).first():
                raise HTTPException(409, "има потребител с това име")
            uid = c.execute(insert(db.users).values(username=body.username, role=body.role, active=True,
                                                    password_hash=security.hash_password(body.password))
                            .returning(db.users.c.id)).scalar_one()
            cardstore.audit(c, user["username"], "user_created", {"username": body.username, "role": body.role})
        return {"id": uid, "username": body.username, "role": body.role, "active": True}

    @app.put("/api/admin/users/{uid}")
    def update_user(uid: int, body: UserUpdateIn, user: dict = Depends(admin_user)):
        u = db.users
        with engine.begin() as c:
            row = c.execute(select(u).where(u.c.id == uid)).mappings().first()
            if row is None:
                raise HTTPException(404, "няма такъв потребител")
            vals = {}
            if body.role is not None and body.role != row["role"]:
                vals["role"] = body.role
            if body.active is not None and body.active != row["active"]:
                vals["active"] = body.active
            if uid == user["id"] and (vals.get("role", "admin") != "admin" or vals.get("active") is False):
                raise HTTPException(409, "не можете да спрете или да смените ролята на собствения си профил")
            if row["role"] == "admin" and row["active"] and (vals.get("role", "admin") != "admin" or vals.get("active") is False):
                admins = c.execute(select(func.count()).select_from(u).where(u.c.role == "admin", u.c.active.is_(True))).scalar()
                if admins <= 1:
                    raise HTTPException(409, "трябва да остане поне един активен администратор")
            if body.password:
                vals["password_hash"] = security.hash_password(body.password)
            if vals:
                c.execute(update(u).where(u.c.id == uid).values(**vals))
                if "password_hash" in vals or vals.get("active") is False or "role" in vals:
                    # излиза от всички устройства – новите права/парола важат веднага
                    c.execute(delete(db.sessions).where(db.sessions.c.user_id == uid))
                cardstore.audit(c, user["username"], "user_updated", {
                    "username": row["username"], **{k: v for k, v in vals.items() if k != "password_hash"},
                    **({"password": "сменена"} if "password_hash" in vals else {})})
        return {"id": uid, "username": row["username"], "role": vals.get("role", row["role"]),
                "active": vals.get("active", row["active"])}

    @app.post("/api/admin/me/password")
    def change_own_password(body: PasswordChangeIn, request: Request, user: dict = Depends(current_user)):
        u = db.users
        with engine.begin() as c:
            pw = c.execute(select(u.c.password_hash).where(u.c.id == user["id"])).scalar_one()
            if not security.verify_password(body.old_password, pw):
                raise HTTPException(403, "грешна текуща парола")
            c.execute(update(u).where(u.c.id == user["id"]).values(password_hash=security.hash_password(body.new_password)))
            # другите сесии (други устройства) излизат; текущата остава
            tok = request.cookies.get(COOKIE, "")
            c.execute(delete(db.sessions).where(db.sessions.c.user_id == user["id"],
                                                db.sessions.c.token_hash != security.token_hash(tok)))
            cardstore.audit(c, user["username"], "password_changed", {"username": user["username"]})
        return {"ok": True}

    # ------------------------------------------------------------ колонки
    @app.get("/api/admin/devices")
    def list_devices(user: dict = Depends(admin_user)):
        with engine.connect() as c:
            rev = cardstore.current_rev(c)
            interval = sync_interval(c)
            copies = {d: backups.latest(c, d) for d in c.execute(select(db.devices.c.id)).scalars().all()}
            rows = c.execute(select(db.devices, db.sites.c.name.label("site"))
                             .join(db.sites, db.devices.c.site_id == db.sites.c.id)
                             .order_by(db.devices.c.id)).mappings().all()
            now = db.utcnow()
            tank_info = {r["id"]: tanks.full(c, r["id"], now) for r in rows}
        out = []
        for r in rows:
            try:
                status = json.loads(r["last_status"]) if r["last_status"] else {}
            except ValueError:
                status = {}
            until = db.as_utc(r["remote_until"])
            out.append({"id": r["id"], "name": r["name"], "site": r["site"], "active": r["active"],
                        "last_seen_at": iso(r["last_seen_at"]), "sw_version": r["sw_version"],
                        "cards_up_to_date": r["last_cards_rev"] == rev, "status": status,
                        "remote_until": iso(until) if until and until > db.utcnow() else None,
                        "backup": backups.summary(copies[r["id"]]) if copies.get(r["id"]) else None,
                        "remote": status.get("remote") or {}, "sync_interval_s": interval,
                        "tank": tank_info[r["id"]]})
        return out

    # ------------------------------------------------------------ резервоар на колонката
    @app.get("/api/admin/tanks")
    def list_tanks(user: dict = Depends(current_user)):
        """За таблото: нивото на резервоара на всяка активна колонка (виждат го всички потребители)."""
        now = db.utcnow()
        with engine.connect() as c:
            rows = c.execute(select(db.devices.c.id, db.devices.c.name, db.sites.c.name.label("site"))
                             .join(db.sites, db.devices.c.site_id == db.sites.c.id)
                             .where(db.devices.c.active.is_(True)).order_by(db.sites.c.name, db.devices.c.name)).all()
            return [{"device_id": r.id, "name": r.name, "site": r.site, **tanks.summary(c, r.id, now)} for r in rows]

    @app.post("/api/admin/devices/{device_id}/tank")
    def tank_operation(device_id: str, body: TankIn, user: dict = Depends(admin_user)):
        now = db.utcnow()
        with engine.begin() as c:
            if not c.execute(select(db.devices.c.id).where(db.devices.c.id == device_id)).first():
                raise HTTPException(404, "няма такава колонка")
            try:
                tanks.add(c, device_id, body.kind, body.liters, body.note, user["username"], now)
            except ValueError as e:
                raise HTTPException(422, str(e))
            return tanks.full(c, device_id, now)

    # външни съдове до резервоара: добавяне, преливане в основния, махане
    def _vessel_op(device_id: str, op):
        now = db.utcnow()
        with engine.begin() as c:
            if not c.execute(select(db.devices.c.id).where(db.devices.c.id == device_id)).first():
                raise HTTPException(404, "няма такава колонка")
            try:
                op(c, now)
            except LookupError as e:
                raise HTTPException(404, str(e))
            except ValueError as e:
                raise HTTPException(422, str(e))
            return tanks.full(c, device_id, now)

    @app.post("/api/admin/devices/{device_id}/vessels")
    def vessels_add(device_id: str, body: VesselsIn, user: dict = Depends(admin_user)):
        return _vessel_op(device_id, lambda c, now: tanks.add_vessels(
            c, device_id, body.capacity_l, body.count, body.note, user["username"], now))

    @app.post("/api/admin/devices/{device_id}/vessels/{vessel_id}/transfer")
    def vessel_transfer(device_id: str, vessel_id: int, body: VesselTransferIn, user: dict = Depends(admin_user)):
        return _vessel_op(device_id, lambda c, now: tanks.transfer(
            c, device_id, vessel_id, body.liters, body.note, user["username"], now))

    @app.post("/api/admin/devices/{device_id}/vessels/{vessel_id}/remove")
    def vessel_remove(device_id: str, vessel_id: int, body: VesselRemoveIn, user: dict = Depends(admin_user)):
        return _vessel_op(device_id, lambda c, now: tanks.remove_vessel(
            c, device_id, vessel_id, body.note, user["username"], now))

    @app.get("/api/admin/sync-interval")
    def get_sync_interval(user: dict = Depends(admin_user)):
        with engine.connect() as c:
            return {"seconds": sync_interval(c), "choices": list(SYNC_CHOICES)}

    @app.put("/api/admin/sync-interval")
    def set_sync_interval(body: SyncIntervalIn, user: dict = Depends(admin_user)):
        if body.seconds not in SYNC_CHOICES:
            raise HTTPException(422, f"позволени стойности (s): {', '.join(map(str, SYNC_CHOICES))}")
        with engine.begin() as c:
            old = sync_interval(c)
            if c.execute(select(db.meta.c.key).where(db.meta.c.key == "sync_interval_s")).first():
                c.execute(update(db.meta).where(db.meta.c.key == "sync_interval_s").values(value=body.seconds))
            else:
                c.execute(insert(db.meta).values(key="sync_interval_s", value=body.seconds))
            cardstore.audit(c, user["username"], "sync_interval", {"from": old, "to": body.seconds})
        return {"seconds": body.seconds}

    @app.get("/api/admin/events")
    def list_events(date_from: date | None = None, date_to: date | None = None, q: str = "",
                    level: str = Query("", pattern="^(|problem|info|warn|error)$"),
                    limit: int = Query(500, ge=1, le=5000), user: dict = Depends(admin_user)):
        with engine.connect() as c:
            return events.list_events(c, tz, date_from, date_to, level, q, limit)

    # ------------------------------------------------------------ мрежи на колонката (Wi-Fi, 4G)
    def queue_command(device_id: str, kind: str, data: dict, user: dict, target: str = "", detail: dict | None = None) -> dict:
        now = db.utcnow()
        with engine.begin() as c:
            if not c.execute(select(db.devices.c.id).where(db.devices.c.id == device_id, db.devices.c.active.is_(True))).first():
                raise HTTPException(404, "няма такава колонка")
            commands.expire(c, now)
            if commands.waiting(c, device_id):
                raise HTTPException(409, "колонката още изпълнява предишната команда – изчакайте")
            commands.add(c, device_id, kind, data, user["username"], now, target)
            if kind != "wifi_scan":  # паролата не влиза в дневника
                cardstore.audit(c, user["username"], kind, {"device": device_id, **(detail or {"ssid": data.get("ssid")})})
        return {"ok": True}

    @app.get("/api/admin/devices/{device_id}/backups")
    def device_backups(device_id: str, user: dict = Depends(admin_user)):
        with engine.begin() as c:
            return {"backups": backups.listing(c, device_id), **commands.overview(c, device_id, db.utcnow())}

    @app.post("/api/admin/devices/{device_id}/restore")
    def restore_device(device_id: str, body: RestoreIn, user: dict = Depends(admin_user)):
        """Връща калибрацията и настройките от избраното копие и праща наново всички карти."""
        with engine.connect() as c:
            row = backups.get(c, device_id, body.backup_id)
        if row is None:
            raise HTTPException(404, "няма такова копие")
        s = backups.summary(row)
        return queue_command(device_id, "restore_data", json.loads(row["data"]), user,
                             target=s["created_at"], detail={"backup": s})

    @app.get("/api/admin/devices/{device_id}/network")
    def device_network(device_id: str, user: dict = Depends(admin_user)):
        with engine.begin() as c:
            return commands.overview(c, device_id, db.utcnow())

    @app.post("/api/admin/devices/{device_id}/network/scan")
    def wifi_scan(device_id: str, user: dict = Depends(admin_user)):
        return queue_command(device_id, "wifi_scan", {}, user)

    @app.post("/api/admin/devices/{device_id}/network/connect")
    def wifi_connect(device_id: str, body: WifiIn, user: dict = Depends(admin_user)):
        if len(body.ssid.encode()) > 32 or any(ord(ch) < 32 for ch in body.ssid):
            raise HTTPException(422, "невалидно име на мрежа")
        if body.password and not (len(body.password) >= 8 and all(32 <= ord(ch) < 127 for ch in body.password)):
            raise HTTPException(422, "паролата трябва да е 8–63 знака на латиница")
        return queue_command(device_id, "wifi_connect", {"ssid": body.ssid, "password": body.password}, user)

    @app.post("/api/admin/devices/{device_id}/network/forget")
    def wifi_forget(device_id: str, body: WifiIn, user: dict = Depends(admin_user)):
        return queue_command(device_id, "wifi_forget", {"ssid": body.ssid}, user)

    # ------------------------------------------------------------ отдалечен достъп до колонка
    @app.post("/api/admin/devices/{device_id}/remote")
    def open_remote(device_id: str, body: RemoteOpenIn, user: dict = Depends(admin_user)):
        """Разрешава отдалечен достъп за 1–4 часа. Изисква паролата отново. Колонката го отваря до 1 мин
        (само когато никой не зарежда) и го затваря сама при изтичане."""
        with engine.begin() as c:
            pw = c.execute(select(db.users.c.password_hash).where(db.users.c.id == user["id"])).scalar_one()
            ok = security.verify_password(body.password, pw)
            if not ok:  # записва се (транзакцията приключва нормално), после грешка
                cardstore.audit(c, user["username"], "remote_open_denied", {"device": device_id})
        if not ok:
            raise HTTPException(403, "грешна парола")
        with engine.begin() as c:
            until = db.utcnow() + timedelta(hours=body.hours)
            n = c.execute(update(db.devices).where(db.devices.c.id == device_id, db.devices.c.active.is_(True))
                          .values(remote_until=until)).rowcount
            if not n:
                raise HTTPException(404, "няма такава колонка")
            cardstore.audit(c, user["username"], "remote_open", {"device": device_id, "until": until.isoformat()})
        return {"device": device_id, "remote_until": until.isoformat()}

    @app.post("/api/admin/devices/{device_id}/remote/close")
    def close_remote(device_id: str, user: dict = Depends(admin_user)):
        with engine.begin() as c:
            n = c.execute(update(db.devices).where(db.devices.c.id == device_id).values(remote_until=None)).rowcount
            if not n:
                raise HTTPException(404, "няма такава колонка")
            cardstore.audit(c, user["username"], "remote_close", {"device": device_id})
        return {"device": device_id, "remote_until": None}

    @app.get("/api/admin/devices/{device_id}/remote-log")
    def remote_log(device_id: str, user: dict = Depends(admin_user)):
        a = db.audit_log
        with engine.connect() as c:
            rows = c.execute(select(a).where(a.c.action.like("remote%")).order_by(a.c.id.desc()).limit(500)).all()
        out = []
        for r in rows:
            try:
                d = json.loads(r.detail)
            except ValueError:
                d = {}
            if d.get("device") == device_id:
                out.append({"at": iso(r.at), "actor": r.actor, "action": r.action, "detail": d})
            if len(out) >= 50:
                break
        return out

    # ------------------------------------------------------------ системни
    @app.get("/healthz")
    def healthz():
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
        return {"ok": True, "version": VERSION}

    # app.js/app.css се искат с отпечатък на съдържанието – след обновяване браузърът винаги взима новите
    index_html = (STATIC_DIR / "index.html").read_text("utf-8")
    for name in ("app.js", "app.css"):
        digest = hashlib.sha256((STATIC_DIR / name).read_bytes()).hexdigest()[:12]
        index_html = index_html.replace(f'"/static/{name}"', f'"/static/{name}?v={digest}"')

    @app.get("/", include_in_schema=False)
    def index():
        return HTMLResponse(index_html, headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app
