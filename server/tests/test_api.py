import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from app import db
from conftest import API_KEY, login


def tx(card="0001193046", liters=12.5, when="2026-12-14T10:00:00+02:00", **kw):
    return {"id": str(uuid.uuid4()), "card": card, "registration": "", "started_at": when,
            "liters": liters, **kw}


def add_card(client, card="0001193046", reg="CB7171CO", company="Транспрес Грийн", active=True):
    r = client.put("/api/admin/cards", json={"card_number": card, "registration": reg, "company": company, "active": active})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------ колонка
def test_device_requires_key(client):
    assert client.post("/api/device/v1/sync", json={}).status_code == 401
    assert client.post("/api/device/v1/sync", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_first_sync_gets_full_card_list(client, device):
    login(client)
    add_card(client, "0001193046", "CB7171CO")
    add_card(client, "0001000002", "CB8383OM")
    r = device(cards_rev=0).json()
    assert r["cards"]["full"] is True
    assert {c["card"] for c in r["cards"]["upsert"]} == {"0001193046", "0001000002"}
    assert r["next_sync_s"] == 600


def test_delta_sync_and_deactivation(client, device):
    login(client)
    add_card(client, "0001193046", "CB7171CO")
    rev1 = device(cards_rev=0).json()["cards"]["rev"]

    # нищо ново -> празна делта
    d = device(cards_rev=rev1).json()["cards"]
    assert d == {"rev": rev1, "full": False, "upsert": [], "remove": []}

    # спираме картата и добавяме нова
    add_card(client, "0001193046", "CB7171CO", active=False)
    add_card(client, "0001000002", "CB8383OM")
    d = device(cards_rev=rev1).json()["cards"]
    assert d["full"] is False
    assert d["remove"] == ["0001193046"]
    assert [c["card"] for c in d["upsert"]] == ["0001000002"]


def test_unchanged_card_does_not_bump_rev(client, device):
    login(client)
    add_card(client)
    rev = device(cards_rev=0).json()["cards"]["rev"]
    assert add_card(client)["result"] == "unchanged"
    assert device(cards_rev=rev).json()["cards"]["upsert"] == []


def test_server_reset_forces_full_list(client, device):
    login(client)
    add_card(client)
    d = device(cards_rev=999).json()["cards"]  # колонката има ревизия, по-нова от сървъра
    assert d["full"] is True and len(d["upsert"]) == 1


def test_transactions_idempotent(client, device):
    login(client)
    add_card(client)
    t = tx()
    assert device(transactions=[t]).json()["accepted"] == [t["id"]]
    assert device(transactions=[t]).json()["accepted"] == [t["id"]]  # повторно изпращане след прекъсване
    data = client.get("/api/admin/transactions").json()
    assert data["total_count"] == 1
    row = data["rows"][0]
    assert row["registration"] == "CB7171CO" and row["company"] == "Транспрес Грийн"
    assert row["liters"] == 12.5 and row["site"] == "Божурище"


def test_bad_transaction_rejected_others_accepted(client, device):
    good, bad_card, naive_time = tx(), tx(card="xyz!"), tx(when="2026-12-14T10:00:00")
    r = device(transactions=[good, bad_card, naive_time]).json()
    assert r["accepted"] == [good["id"]]
    assert {x["id"] for x in r["rejected"]} == {bad_card["id"], naive_time["id"]}


def test_future_time_flagged(client, device):
    future = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    device(transactions=[tx(when=future)])
    login(client)
    assert "clock_suspect" in client.get("/api/admin/transactions").json()["rows"][0]["flags"]


def test_unknown_and_inactive_card_flagged(client, device):
    login(client)
    add_card(client, "0001000002", "CB8383OM", active=False)
    device(transactions=[tx(card="0009999999"), tx(card="0001000002")])
    flags = {r["card_number"]: r["flags"] for r in client.get("/api/admin/transactions").json()["rows"]}
    assert "unknown_card" in flags["0009999999"]
    assert "inactive_card" in flags["0001000002"]


def test_device_status_visible(client, device):
    login(client)
    device(cards_rev=0, sw_version="2.0.0", status={"signal": -71})
    d = client.get("/api/admin/devices").json()[0]
    assert d["sw_version"] == "2.0.0" and d["status"] == {"signal": -71} and d["last_seen_at"]


# ------------------------------------------------------------------ права
def test_admin_requires_login(client):
    assert client.get("/api/admin/cards").status_code == 401
    assert client.get("/api/admin/transactions.csv").status_code == 401


def test_viewer_cannot_edit(client):
    login(client, "viewer", "viewer-pass-123")
    assert client.get("/api/admin/cards").status_code == 200
    r = client.put("/api/admin/cards", json={"card_number": "1", "registration": "CB1", "company": ""})
    assert r.status_code == 403


def test_wrong_password_and_rate_limit(client):
    for _ in range(10):
        assert client.post("/api/admin/login", json={"username": "admin", "password": "x"}).status_code == 401
    assert client.post("/api/admin/login", json={"username": "admin", "password": "admin-pass-123"}).status_code == 429


def test_card_validation(client):
    login(client)
    assert client.put("/api/admin/cards", json={"card_number": "abc!", "registration": "CB1"}).status_code == 422


# ------------------------------------------------------------------ справки и експорт
def test_csv_export_matches_legacy_format(client, device):
    login(client)
    add_card(client)
    device(transactions=[tx(liters=3.253, when="2026-08-08T18:23:24+00:00")])
    body = client.get("/api/admin/transactions.csv").content.decode("utf-8-sig").splitlines()
    assert body[0] == '"Дата/час";"Обект";"Количество";"Карта";"Машина";"Водач";"Фирма"'
    # 18:23 UTC = 21:23 българско лятно време
    assert body[1] == '"2026-08-08 21:23:24";"Божурище";"3.253";"0001193046";"CB7171CO";"";"Транспрес Грийн"'


def test_reports(client, device):
    login(client)
    add_card(client, "0001193046", "CB7171CO", "Транспрес Грийн")
    add_card(client, "0001000002", "CB8383OM", "Транспрес Деливъри")
    device(transactions=[
        tx("0001193046", 10, "2026-12-09T09:00:00+02:00"),
        tx("0001193046", 0, "2026-12-10T09:00:00+02:00"),
        tx("0001000002", 5, "2026-12-10T23:30:00+02:00"),
        tx("0009999999", 1, "2026-12-10T10:00:00+02:00"),
    ])
    v = {r["registration"]: r for r in client.get("/api/admin/reports/by-vehicle").json()["rows"]}
    assert v["CB7171CO"]["fills"] == 2 and v["CB7171CO"]["zero_fills"] == 1 and v["CB7171CO"]["liters"] == 10

    c = {r["company"]: r["liters"] for r in client.get("/api/admin/reports/by-company").json()["rows"]}
    assert c == {"Транспрес Грийн": 10, "Транспрес Деливъри": 5, "(без фирма)": 1}

    days = {r["day"]: r["fills"] for r in client.get("/api/admin/reports/by-day").json()["rows"]}
    assert days == {"2026-12-09": 1, "2026-12-10": 3}  # 23:30 (21:30 UTC) се брои към 10-ти – българско време

    an = client.get("/api/admin/reports/anomalies").json()["rows"]
    assert {a["card_number"] for a in an} == {"0001193046", "0009999999"}

    filt = client.get("/api/admin/reports/by-day?date_from=2026-12-10&date_to=2026-12-10").json()
    assert filt["totals"]["fills"] == 3

    csv_text = client.get("/api/admin/reports/by-company.csv").content.decode("utf-8-sig")
    assert csv_text.splitlines()[0] == '"Фирма";"МПС";"Зареждания";"С 0 L";"Литри"'
    assert client.get("/api/admin/reports/nope").status_code == 404


def test_search_bar(client, device):
    login(client)
    add_card(client, "0001193046", "CB7171CO", "Транспрес Грийн")
    add_card(client, "0001000002", "CB8383OM", "Транспрес Деливъри")
    device(transactions=[tx("0001193046", 10), tx("0001000002", 5)])

    def regs(q):
        return {r["registration"] for r in client.get("/api/admin/transactions", params={"q": q}).json()["rows"]}
    assert regs("Деливъри") == {"CB8383OM"}          # по фирма
    assert regs("cb 7171") == {"CB7171CO"}           # по рег. № – малки букви, на части
    assert regs("1193") == {"CB7171CO"}              # по част от карта
    assert regs("Транспрес") == {"CB7171CO", "CB8383OM"}
    assert regs("Транспрес 8383") == {"CB8383OM"}    # всички думи трябва да съвпаднат
    assert regs("няма-такъв") == set()
    rep = client.get("/api/admin/reports/by-vehicle", params={"q": "Грийн"}).json()
    assert [r["registration"] for r in rep["rows"]] == ["CB7171CO"]


# ------------------------------------------------------------------ външно API
def _age_all(app):
    with app.state.engine.begin() as c:
        c.execute(update(db.transactions).values(received_at=datetime.now(timezone.utc) - timedelta(minutes=1)))


def test_external_api_requires_key(client):
    assert client.get("/api/v1/transactions").status_code == 401
    assert client.get("/api/v1/transactions", headers={"X-API-Key": "wrong"}).status_code == 401


def test_external_incremental_pull(app, client, device):
    h = {"X-API-Key": API_KEY}
    device(transactions=[tx(), tx(), tx()])

    # току-що получени записи се задържат 30 s
    assert client.get("/api/v1/transactions", headers=h).json()["items"] == []

    _age_all(app)
    p1 = client.get("/api/v1/transactions?limit=2", headers=h).json()
    assert len(p1["items"]) == 2 and p1["has_more"] is True
    p2 = client.get(f"/api/v1/transactions?since_seq={p1['next_seq']}", headers=h).json()
    assert len(p2["items"]) == 1 and p2["has_more"] is False

    # закъсняло зареждане (старо по дата) идва след курсора
    device(transactions=[tx(when="2026-01-01T08:00:00+02:00")])
    _age_all(app)
    p3 = client.get(f"/api/v1/transactions?since_seq={p2['next_seq']}", headers=h).json()
    assert len(p3["items"]) == 1 and p3["items"][0]["started_at"].startswith("2026-01-01")
    assert client.get(f"/api/v1/transactions?since_seq={p3['next_seq']}", headers=h).json()["items"] == []


def test_external_cards_and_reports(client, device):
    login(client)
    add_card(client)
    h = {"X-API-Key": API_KEY}
    cards = client.get("/api/v1/cards", headers=h).json()
    assert cards[0]["card_number"] == "0001193046" and cards[0]["registration"] == "CB7171CO"
    assert client.get("/api/v1/reports/by-company", headers=h).status_code == 200


def test_openapi_hides_admin(client):
    paths = client.get("/api/openapi.json").json()["paths"]
    assert "/api/v1/transactions" in paths and "/api/device/v1/sync" in paths
    assert not any(p.startswith("/api/admin") for p in paths)


def test_health_and_ui(client):
    assert client.get("/healthz").json()["ok"] is True
    assert "AdBlue" in client.get("/").text


# ------------------------------------------------------------------ калибровъчни карти, API ключове
def test_calibration_card_kind_goes_to_device(client, device):
    login(client)
    r = client.put("/api/admin/cards", json={"card_number": "0001000077", "registration": "KALIBROVKA",
                                             "company": "", "active": True, "kind": "calibration", "note": ""})
    assert r.status_code == 422                                   # трябва име в бележката
    r = client.put("/api/admin/cards", json={"card_number": "0001000077", "registration": "KALIBROVKA",
                                             "company": "", "active": True, "kind": "calibration", "note": "Петър"})
    assert r.status_code == 200, r.text
    up = {c["card"]: c for c in device(cards_rev=0).json()["cards"]["upsert"]}
    assert up["0001000077"]["kind"] == "calibration" and up["0001000077"]["name"] == "Петър"
    assert [c for c in client.get("/api/admin/cards").json() if c["card_number"] == "0001000077"][0]["kind"] == "calibration"
    assert client.put("/api/admin/cards", json={"card_number": "0001000077", "registration": "X1",
                                                "kind": "boss"}).status_code == 422


def test_import_without_kind_keeps_calibration(app):
    from app import cardstore
    with app.state.engine.begin() as c:
        cardstore.upsert_card(c, card_number="0001000077", registration="KALIBROVKA", company="", active=True,
                              note="Петър", actor="t", kind="calibration")
        cardstore.upsert_card(c, card_number="0001000077", registration="KALIBROVKA", company="", active=True,
                              note="Петър", actor="import")   # вносът не подава kind
        assert c.execute(db.cards.select()).mappings().first()["kind"] == "calibration"


def test_api_clients_create_use_revoke(client):
    login(client)
    r = client.post("/api/admin/api-clients", json={"name": "ERP счетоводство"})
    assert r.status_code == 200
    key, cid = r.json()["api_key"], r.json()["id"]
    assert len(key) >= 32 and cid
    assert key not in client.get("/api/admin/api-clients").text          # ключът не се показва повторно
    assert client.get("/api/v1/cards", headers={"X-API-Key": key}).status_code == 200
    assert client.post(f"/api/admin/api-clients/{cid}/revoke").status_code == 200
    assert client.get("/api/v1/cards", headers={"X-API-Key": key}).status_code == 401
    assert client.post("/api/admin/api-clients/nope/revoke").status_code == 404


def test_api_clients_admin_only(client):
    login(client, "viewer", "viewer-pass-123")
    assert client.get("/api/admin/api-clients").status_code == 403
    assert client.post("/api/admin/api-clients", json={"name": "x"}).status_code == 403


def test_v1_transactions_by_card_number(client, device, app):
    login(client)
    add_card(client, "0001193046", "CB7171CO")
    add_card(client, "0001000002", "CB8383OM")
    device(cards_rev=0, transactions=[tx("0001193046", 10), tx("0001000002", 20)])
    old = datetime.now(timezone.utc) - timedelta(minutes=5)
    with app.state.engine.begin() as c:
        c.execute(update(db.transactions).values(received_at=old))
    h = {"X-API-Key": API_KEY}
    items = client.get("/api/v1/transactions?card_number=1000002", headers=h).json()["items"]
    assert [i["liters"] for i in items] == [20.0]
    assert client.get("/api/v1/transactions?card_number=ХАХА", headers=h).status_code == 422


def test_existing_database_gets_kind_column(tmp_path):
    import sqlite3
    from app.config import Settings
    from app.main import create_app
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE cards (card_number VARCHAR(10) PRIMARY KEY, registration VARCHAR(20) NOT NULL, "
              "company_id INTEGER, active BOOLEAN NOT NULL, note TEXT NOT NULL, legacy_number VARCHAR(40), "
              "rev BIGINT NOT NULL, updated_at DATETIME NOT NULL, updated_by VARCHAR(100) NOT NULL)")
    c.commit(); c.close()
    create_app(Settings(database_url=f"sqlite:///{p}", cookie_secure=False))
    assert "kind" in {r[1] for r in sqlite3.connect(p).execute("PRAGMA table_info(cards)")}


# ------------------------------------------------------------------ честота на синхронизация от уеб
def test_sync_interval_from_web(client, device):
    assert device().json()["next_sync_s"] == 600
    login(client, "viewer", "viewer-pass-123")
    assert client.put("/api/admin/sync-interval", json={"seconds": 60}).status_code == 403
    login(client)
    assert client.put("/api/admin/sync-interval", json={"seconds": 7}).status_code == 422
    assert client.put("/api/admin/sync-interval", json={"seconds": 120}).status_code == 200
    assert client.get("/api/admin/sync-interval").json()["seconds"] == 120
    assert device().json()["next_sync_s"] == 120
    assert client.put("/api/admin/sync-interval", json={"seconds": 30}).status_code == 200
    assert device().json()["next_sync_s"] == 30
    assert client.get("/api/admin/devices").json()[0]["sync_interval_s"] == 30


# ------------------------------------------------------------------ отдалечен достъп
def test_remote_access_open_close_and_log(client, device):
    assert device().json()["remote_until"] is None
    login(client)
    r = client.post("/api/admin/devices/boz-1/remote", json={"password": "грешна", "hours": 2})
    assert r.status_code == 403
    assert device().json()["remote_until"] is None
    assert client.post("/api/admin/devices/boz-1/remote", json={"password": "admin-pass-123", "hours": 9}).status_code == 422
    assert client.post("/api/admin/devices/nope/remote", json={"password": "admin-pass-123"}).status_code == 404
    r = client.post("/api/admin/devices/boz-1/remote", json={"password": "admin-pass-123", "hours": 2})
    assert r.status_code == 200
    until = device().json()["remote_until"]
    assert until and datetime.fromisoformat(until) - datetime.now(timezone.utc) > timedelta(minutes=119)

    # колонката докладва: отворено, после вход
    device(status={"remote": {"active": True, "ssh_sessions": 0}})
    device(status={"remote": {"active": True, "ssh_sessions": 1, "ssh_from": ["100.64.0.2"]}})
    dev = client.get("/api/admin/devices").json()[0]
    assert dev["remote"]["active"] is True and dev["remote_until"]

    assert client.post("/api/admin/devices/boz-1/remote/close").status_code == 200
    assert device(status={"remote": {"active": True, "ssh_sessions": 1}}).json()["remote_until"] is None
    device(status={"remote": {"active": False, "ssh_sessions": 0}})

    log = [x["action"] for x in client.get("/api/admin/devices/boz-1/remote-log").json()]
    assert log == ["remote_device_closed", "remote_close", "remote_login", "remote_device_opened",
                   "remote_open", "remote_open_denied"]


def test_remote_access_admin_only(client):
    login(client, "viewer", "viewer-pass-123")
    assert client.post("/api/admin/devices/boz-1/remote", json={"password": "viewer-pass-123"}).status_code == 403
    assert client.post("/api/admin/devices/boz-1/remote/close").status_code == 403
    assert client.get("/api/admin/devices/boz-1/remote-log").status_code == 403


def test_remote_access_expires(app, client, device):
    login(client)
    client.post("/api/admin/devices/boz-1/remote", json={"password": "admin-pass-123", "hours": 1})
    with app.state.engine.begin() as c:
        c.execute(update(db.devices).values(remote_until=datetime.now(timezone.utc) - timedelta(seconds=1)))
    assert device().json()["remote_until"] is None
    assert client.get("/api/admin/devices").json()[0]["remote_until"] is None


# ------------------------------------------------------------------ потребители и права
def test_users_admin_creates_and_roles(client):
    login(client)
    assert client.post("/api/admin/users", json={"username": "ivan", "password": "kratka", "role": "user"}).status_code == 422
    assert client.post("/api/admin/users", json={"username": "ivan", "password": "parola-123", "role": "boss"}).status_code == 422
    r = client.post("/api/admin/users", json={"username": "ivan", "password": "parola-123", "role": "user"})
    assert r.status_code == 200
    uid = r.json()["id"]
    assert client.post("/api/admin/users", json={"username": "IVAN", "password": "parola-123", "role": "user"}).status_code == 409
    assert {u["username"]: u["role"] for u in client.get("/api/admin/users").json()}["ivan"] == "user"

    # обикновен: карти за МПС – да; калибровъчни, колонки, API, потребители – не
    login(client, "ivan", "parola-123")
    assert client.get("/api/admin/me").json()["role"] == "user"
    assert client.put("/api/admin/cards", json={"card_number": "0001000005", "registration": "CB1111AA",
                                                "company": "Фирма", "active": True}).status_code == 200
    assert client.put("/api/admin/cards", json={"card_number": "0001000006", "registration": "KALIBROVKA",
                                                "company": "", "kind": "calibration", "note": "Иван"}).status_code == 403
    for path in ("/api/admin/devices", "/api/admin/api-clients", "/api/admin/users", "/api/admin/sync-interval"):
        assert client.get(path).status_code == 403, path
    assert client.get("/api/admin/transactions").status_code == 200

    # не може да промени съществуваща калибровъчна карта (да я превърне в обикновена)
    login(client)
    client.put("/api/admin/cards", json={"card_number": "0001000007", "registration": "KALIBROVKA", "company": "",
                                         "kind": "calibration", "note": "Петър"})
    login(client, "ivan", "parola-123")
    assert client.put("/api/admin/cards", json={"card_number": "0001000007", "registration": "CB2222BB",
                                                "company": ""}).status_code == 403

    # смяна на права – излиза веднага
    login(client)
    other = client.__class__(client.app)
    login(other, "ivan", "parola-123")
    assert client.put(f"/api/admin/users/{uid}", json={"role": "viewer"}).status_code == 200
    assert other.get("/api/admin/me").status_code == 401
    login(other, "ivan", "parola-123")
    assert other.put("/api/admin/cards", json={"card_number": "0001000005", "registration": "CB1111AA",
                                               "company": "Фирма"}).status_code == 403

    # спиране – не може да влезе
    assert client.put(f"/api/admin/users/{uid}", json={"active": False}).status_code == 200
    assert other.get("/api/admin/me").status_code == 401
    assert other.post("/api/admin/login", json={"username": "ivan", "password": "parola-123"}).status_code == 401

    # нова парола от администратор
    client.put(f"/api/admin/users/{uid}", json={"active": True, "password": "nova-parola-1"})
    assert other.post("/api/admin/login", json={"username": "ivan", "password": "nova-parola-1"}).status_code == 200


def test_last_admin_protected(client):
    login(client)
    users = {u["username"]: u["id"] for u in client.get("/api/admin/users").json()}
    me_id = users["admin"]
    assert client.put(f"/api/admin/users/{me_id}", json={"role": "user"}).status_code == 409
    assert client.put(f"/api/admin/users/{me_id}", json={"active": False}).status_code == 409
    r = client.post("/api/admin/users", json={"username": "admin2", "password": "parola-123", "role": "admin"})
    other = client.__class__(client.app)
    login(other, "admin2", "parola-123")
    assert other.put(f"/api/admin/users/{me_id}", json={"role": "user"}).status_code == 200
    # admin2 е последният администратор – не може да го спре никой (вкл. себе си)
    assert other.put(f"/api/admin/users/{r.json()['id']}", json={"active": False}).status_code == 409


def test_change_own_password(client):
    login(client, "viewer", "viewer-pass-123")
    assert client.post("/api/admin/me/password", json={"old_password": "грешна", "new_password": "nova-parola-1"}).status_code == 403
    assert client.post("/api/admin/me/password", json={"old_password": "viewer-pass-123", "new_password": "nova-parola-1"}).status_code == 200
    assert client.get("/api/admin/me").status_code == 200  # текущата сесия остава
    other = client.__class__(client.app)
    assert other.post("/api/admin/login", json={"username": "viewer", "password": "viewer-pass-123"}).status_code == 401
    login(other, "viewer", "nova-parola-1")


# ------------------------------------------------------------------ дневник на събитията
def test_device_events_in_admin_panel(client, device):
    ev = {"id": str(uuid.uuid4()), "at": "2026-12-16T09:00:00+00:00", "kind": "power_loss", "level": "error",
          "data": {"last_alive": "2026-12-16T08:54:00+00:00"}}
    other = {"id": str(uuid.uuid4()), "at": "2026-12-15T09:00:00+00:00", "kind": "net_switch", "level": "warn",
             "data": {"old": "wlan0", "new": "wwan0"}}
    bad = [{"kind": "x"}, {"id": "1", "at": "глупост", "kind": "x"}, {"id": "2", "at": "2026-12-15T09:00:00", "kind": "бъдещо", "level": "??", "data": 5}]
    r = device(events=[ev, other, *bad], transactions=[tx()]).json()
    assert r["events_ok"] is True and len(r["accepted"]) == 1  # негодно събитие не спира зарежданията
    assert client.get("/api/admin/events").status_code == 401
    login(client, "viewer", "viewer-pass-123")
    assert client.get("/api/admin/events").status_code == 403
    login(client)
    rows = client.get("/api/admin/events").json()["rows"]
    assert [x["kind"] for x in rows][0] == "power_loss" and len(rows) == 3
    assert rows[0]["title"] == "Спрян ток" and "10:54" in rows[0]["text"] and "6 мин" in rows[0]["text"]
    # поправен часовник: същото id се изпраща пак с нов час – без дублиране
    device(events=[{**ev, "at": "2026-12-16T09:07:00+00:00"}])
    rows = client.get("/api/admin/events", params={"q": "ток"}).json()["rows"]
    assert len(rows) == 1 and rows[0]["at"].startswith("2026-12-16T09:07")
    got = client.get("/api/admin/events", params={"date_to": "2026-12-15", "level": "problem"}).json()["rows"]
    assert [x["text"] for x in got] == ["Wi-Fi → 4G (SIM)"]
    assert client.get("/api/admin/events", params={"level": "boom"}).status_code == 422


def test_every_event_kind_renders_without_data():
    from zoneinfo import ZoneInfo
    from app.events import KINDS
    for kind, (title, fn) in KINDS.items():
        assert title and isinstance(fn({}, datetime.now(timezone.utc), ZoneInfo("Europe/Sofia")), str), kind

def test_wifi_commands(client, device, app):
    login(client)
    base = "/api/admin/devices/boz-1/network"
    secret = "taina-parola-9"
    assert client.get(base).json() == {"pending": None, "last": None, "scan": None}
    assert client.post(f"{base}/connect", json={"ssid": "Нет", "password": "kratka"}).status_code == 422
    assert client.post(f"{base}/connect", json={"ssid": "Net 1", "password": secret}).status_code == 200
    assert client.post(f"{base}/scan").status_code == 409              # една по една
    assert secret not in client.get(base).text                        # паролата не се връща
    r = device().json()
    cmd = r["commands"][0]
    assert cmd["kind"] == "wifi_connect" and cmd["data"] == {"ssid": "Net 1", "password": secret} and r["next_sync_s"] <= 15
    assert device().json()["commands"][0]["id"] == cmd["id"]           # повтаря се, докато няма резултат
    r = device(command_results=[{"id": cmd["id"], "ok": False, "error": "грешна парола"}]).json()
    assert r["commands"] == [] and r["commands_done"] == [cmd["id"]]
    last = client.get(base).json()["last"]
    assert last["ok"] is False and last["error"] == "грешна парола" and last["ssid"] == "Net 1"
    with app.state.engine.connect() as c:                             # паролата е изтрита от базата и я няма в дневника
        dump = str(c.execute(select(db.device_commands)).all()) + str(c.execute(select(db.audit_log)).all())
    assert secret not in dump and "wifi_connect" in dump
    client.post(f"{base}/scan")
    cid = device().json()["commands"][0]["id"]
    device(command_results=[{"id": cid, "ok": True, "networks": [{"ssid": "A", "signal": 50}]}])
    assert client.get(base).json()["scan"]["networks"] == [{"ssid": "A", "signal": 50}]
    client.post(f"{base}/connect", json={"ssid": "Net 2", "password": secret})
    with app.state.engine.begin() as c:                               # колонката не се е обадила 10 мин
        c.execute(update(db.device_commands).values(created_at=db.utcnow() - timedelta(minutes=11)))
    assert device().json()["commands"] == []
    with app.state.engine.connect() as c:
        assert secret not in str(c.execute(select(db.device_commands)).all())


def test_wifi_commands_admin_only(client):
    assert client.get("/api/admin/devices/boz-1/network").status_code == 401
    login(client, "viewer", "viewer-pass-123")
    assert client.post("/api/admin/devices/boz-1/network/scan").status_code == 403

def test_page_asks_for_current_script(client):
    r = client.get("/")
    assert r.headers["cache-control"] == "no-cache" and "text/html" in r.headers["content-type"]
    for name in ("app.js", "app.css"):
        url = re.search(rf'"(/static/{re.escape(name)}\?v=[0-9a-f]{{12}})"', r.text).group(1)
        assert client.get(url).status_code == 200

def test_device_backup_and_restore(client, device):
    login(client)
    base = "/api/admin/devices/boz-1"
    snap = lambda k: {"calibration": {"pulses_per_liter": k, "id": f"cal-{k}", "by": "Иван"},
                      "settings": {"duty": {"max_on_s": 600, "min_off_s": 60}, "dispense": {"max_duration_s": 600, "max_liters": 100}}}
    h1, h2 = "a" * 64, "b" * 64
    assert device().json()["backup_want"] is False                    # стара програма – без отпечатък
    assert device(backup_hash=h1).json()["backup_want"] is True
    assert device(backup_hash=h1, backup=snap(93.9)).json()["backup_want"] is False
    assert device(backup_hash=h1).json()["backup_want"] is False
    device(backup_hash=h2, backup=snap(95))
    bk = client.get(f"{base}/backups").json()["backups"]
    assert [b["pulses_per_liter"] for b in bk] == [95, 93.9] and bk[1]["pump_on_s"] == 600
    assert client.get("/api/admin/devices").json()[0]["backup"]["pulses_per_liter"] == 95
    assert client.post(f"{base}/restore", json={"backup_id": "няма"}).status_code == 404
    assert client.post(f"{base}/restore", json={"backup_id": bk[1]["id"]}).status_code == 200
    cmd = device(backup_hash=h2).json()["commands"][0]
    assert cmd["kind"] == "restore_data" and cmd["data"] == snap(93.9)
    r = device(backup_hash=h1, command_results=[{"id": cmd["id"], "ok": True, "restart": True}]).json()
    assert r["commands"] == [] and r["backup_want"] is False          # старото копие отново е текущото
    d = client.get(f"{base}/backups").json()
    assert d["backups"][0]["pulses_per_liter"] == 93.9 and d["last"]["ok"] and d["last"]["restart"]
    login(client, "viewer", "viewer-pass-123")
    assert client.post(f"{base}/restore", json={"backup_id": bk[1]["id"]}).status_code == 403


def test_dashboard(client, device):
    login(client)
    add_card(client, "0001193046", "CB7171CO", "Транспрес Грийн")
    add_card(client, "0001000002", "CB8383OM", "Транспрес Деливъри")
    device(transactions=[
        tx("0001193046", 10, "2026-12-17T09:00:00+02:00"),   # днес (четвъртък)
        tx("0001000002", 5, "2026-12-17T23:30:00+02:00"),    # днес по българско време
        tx("0001193046", 7, "2026-12-14T08:00:00+02:00"),    # понеделник – същата седмица
        tx("0001193046", 3, "2026-12-01T08:00:00+02:00"),    # същия месец, друга седмица
        tx("0001193046", 50, "2026-11-30T08:00:00+02:00"),   # предишния месец – не се брои
    ])
    d = client.get("/api/admin/dashboard", params={"day": "2026-12-17"}).json()
    assert d["date"] == "2026-12-17"
    assert d["today"]["liters"] == 15 and d["today"]["fills"] == 2
    assert {c["company"]: c["liters"] for c in d["today"]["by_company"]} == {"Транспрес Грийн": 10, "Транспрес Деливъри": 5}
    assert d["week"]["from"] == "2026-12-14" and d["week"]["to"] == "2026-12-20"
    assert [x["liters"] for x in d["week"]["days"]] == [7, 0, 0, 15, 0, 0, 0]
    assert d["week"]["days"][3]["by_company"] == {"Транспрес Грийн": 10, "Транспрес Деливъри": 5}
    assert d["week"]["days"][4]["future"] is True and d["week"]["liters"] == 22
    assert len(d["month"]["days"]) == 31 and d["month"]["liters"] == 25
    assert d["month"]["by_company"][0] == {"company": "Транспрес Грийн", "fills": 3, "vehicles": 1, "liters": 20}
    g = client.get("/api/admin/dashboard", params={"day": "2026-12-17", "company": "Транспрес Деливъри"}).json()
    assert g["month"]["liters"] == 5


def test_dashboard_range(client, device):
    login(client)
    add_card(client, "0001193046", "CB7171CO", "Транспрес Грийн")
    device(transactions=[tx("0001193046", 4, "2026-11-10T09:00:00+02:00"),
                         tx("0001193046", 6, "2026-12-02T09:00:00+02:00")])
    d = client.get("/api/admin/dashboard", params={"day": "2026-12-17", "date_from": "2026-11-01", "date_to": "2026-11-30"}).json()
    r = d["range"]
    assert r["unit"] == "day" and r["day_count"] == 30 and r["liters"] == 4 and len(r["days"]) == 30
    y = client.get("/api/admin/dashboard", params={"day": "2026-12-17", "date_from": "2026-01-01", "date_to": "2026-12-31"}).json()["range"]
    assert y["unit"] == "month" and len(y["days"]) == 12 and y["liters"] == 10
    assert [b["liters"] for b in y["days"]][10:] == [4, 6] and y["days"][11]["weekday"] == "дек 2026"
    assert "range" not in client.get("/api/admin/dashboard").json()


def test_avg_flow(client, device):
    login(client)
    add_card(client, "0001193046", "CB7171CO", "Транспрес Грийн")
    device(transactions=[
        tx("0001193046", 20, "2026-12-17T09:00:00+02:00", flow_s=150),                      # точно: 20 L за 2,5 мин
        tx("0001193046", 10, "2026-12-17T10:00:00+02:00", ended_at="2026-12-17T10:01:43+02:00"),  # старо: 103 s − 13 s
        tx("0001193046", 0, "2026-12-17T11:00:00+02:00", flow_s=0),
    ])
    rows = {r["liters"]: r for r in client.get("/api/admin/transactions").json()["rows"]}
    assert rows[20]["avg_lpm"] == 8.0 and rows[20]["avg_lpm_approx"] is False
    assert rows[10]["avg_lpm"] == 6.7 and rows[10]["avg_lpm_approx"] is True
    assert rows[0]["avg_lpm"] is None


def test_low_flow_event(client, device):
    login(client)
    add_card(client, "0001193046", "CB7171CO", "Транспрес Грийн")
    normal = [tx("0001193046", 20, f"2026-12-16T{8 + i:02d}:00:00+02:00", flow_s=150) for i in range(12)]  # 8 L/min
    device(transactions=normal)
    slow = tx("0001193046", 10, "2026-12-17T09:00:00+02:00", flow_s=120)        # 5 L/min = 62 %
    dead = tx("0001193046", 6, "2026-12-17T10:00:00+02:00", flow_s=120)         # 3 L/min = 38 %
    ok = tx("0001193046", 14, "2026-12-17T11:00:00+02:00", flow_s=120)          # 7 L/min = 88 %
    small = tx("0001193046", 1, "2026-12-17T12:00:00+02:00", flow_s=60)         # малко доливане – без проверка
    device(transactions=[slow, dead, ok, small])
    device(transactions=[slow])                                                 # повторно изпращане – без дубликат
    ev = [e for e in client.get("/api/admin/events").json()["rows"] if e["kind"] == "low_flow"]
    assert sorted(e["level"] for e in ev) == ["error", "warn"]
    warn = next(e for e in ev if e["level"] == "warn")
    assert warn["title"] == "Нисък дебит" and warn["text"].startswith("5,0 L/min при обичайно 8,0 L/min (62 %)")


# ------------------------------------------------------------------ резервоар
def test_tank_level_from_refills_and_counter(app, client, device):
    login(client)
    add_card(client)
    assert client.get("/api/admin/tanks").json()[0]["state"] == "unset"
    base = "/api/admin/devices/boz-1/tank"
    assert client.post(base, json={"kind": "capacity", "liters": 1000}).status_code == 200
    assert client.post(base, json={"kind": "refill", "liters": 1500}).status_code == 422   # повече от резервоара
    assert client.post(base, json={"kind": "level", "liters": 1200}).status_code == 422    # над обема
    # нивото е зададено преди 2 часа; после е доляно и е наливано
    two_h = datetime.now(timezone.utc) - timedelta(hours=2)
    with app.state.engine.begin() as c:
        c.execute(db.tank_log.insert().values(device_id="boz-1", at=two_h, kind="level", liters=300, note="", created_by="admin"))
        c.execute(db.tank_log.insert().values(device_id="boz-1", at=two_h + timedelta(minutes=30), kind="refill",
                                              liters=500, note="доставка", created_by="admin"))
    # важи часът на получаване, не часовникът на колонката (той изостава след спрян ток)
    old = tx(liters=40, when=(two_h + timedelta(minutes=5)).isoformat())          # получено преди зададеното ниво – не се вади
    late_clock = tx(liters=60, when=(two_h - timedelta(hours=3)).isoformat())     # изостанал часовник, но получено след него
    cal = tx(liters=25.5, when=(two_h + timedelta(minutes=10)).isoformat(), status="calibration")
    device(transactions=[old, late_clock, cal])
    with app.state.engine.begin() as c:
        for t_, at in [(old, two_h - timedelta(hours=1)), (late_clock, two_h + timedelta(minutes=10)), (cal, two_h + timedelta(minutes=12))]:
            c.execute(update(db.transactions).where(db.transactions.c.id == t_["id"]).values(received_at=at))
    t = client.get("/api/admin/tanks").json()[0]
    assert t["level_l"] == 300 + 500 - 60 - 25.5 and t["capacity_l"] == 1000
    assert t["percent"] == 71.5 and t["state"] == "ok" and t["last_refill"]["liters"] == 500
    assert t["avg_daily_l"] > 0 and t["days_left"] > 0
    dev = client.get("/api/admin/devices").json()[0]["tank"]
    assert dev["level_l"] == t["level_l"] and [h["kind"] for h in dev["history"]] == ["capacity", "refill", "level"]
    # ново зададено ниво нулира сметката от този момент
    r = client.post(base, json={"kind": "level", "liters": 180, "note": "измерено"})
    assert r.status_code == 200 and r.json()["level_l"] == 180 and r.json()["state"] == "warn"   # 18 %


def test_tank_refill_without_level_starts_from_empty(client):
    login(client)
    base = "/api/admin/devices/boz-1/tank"
    client.post(base, json={"kind": "capacity", "liters": 2000})
    r = client.post(base, json={"kind": "refill", "liters": 150})
    assert r.json()["level_l"] == 150 and r.json()["state"] == "low"   # 7,5 %
    assert client.post("/api/admin/devices/nema/tank", json={"kind": "refill", "liters": 1}).status_code == 404


def test_tank_viewer_sees_but_cannot_change(client):
    login(client, "viewer", "viewer-pass-123")
    assert client.get("/api/admin/tanks").status_code == 200
    assert client.post("/api/admin/devices/boz-1/tank", json={"kind": "refill", "liters": 10}).status_code == 403

def test_vessels_add_transfer_and_total(client):
    login(client)
    tank, ves = "/api/admin/devices/boz-1/tank", "/api/admin/devices/boz-1/vessels"
    client.post(tank, json={"kind": "capacity", "liters": 5000})
    client.post(tank, json={"kind": "level", "liters": 2000})
    r = client.post(ves, json={"capacity_l": 1000, "count": 3, "note": "доставка"})
    assert r.status_code == 200, r.text
    t = r.json()
    assert [v["number"] for v in t["vessels"]] == [1, 2, 3]
    assert all(v["level_l"] == 1000 and v["percent"] == 100 and v["poured_l"] == 0 for v in t["vessels"])
    assert t["vessels_l"] == 3000 and t["level_l"] == 2000 and t["total_l"] == 5000
    h = t["vessel_history"][0]      # добавените наведнъж са един ред
    assert len(t["vessel_history"]) == 1 and h["vessel"] == "№1–№3" and h["count"] == 3 and h["liters"] == 3000
    # целият съд №2 в основния: съдът изчезва, нивото се качва, общото не се променя
    v2 = t["vessels"][1]["id"]
    t = client.post(f"{ves}/{v2}/transfer", json={}).json()
    assert [v["number"] for v in t["vessels"]] == [1, 3]
    assert t["level_l"] == 3000 and t["vessels_l"] == 2000 and t["total_l"] == 5000
    assert t["history"][0]["kind"] == "transfer" and t["history"][0]["liters"] == 1000 and "№2" in t["history"][0]["note"]
    assert client.post(f"{ves}/{v2}/transfer", json={}).status_code == 422      # вече е излят
    # на части: 400 L от съд №1 – остава с 600 L; после остатъкът – и той изчезва
    v1 = t["vessels"][0]["id"]
    assert client.post(f"{ves}/{v1}/transfer", json={"liters": 1200}).status_code == 422   # повече, отколкото има
    t = client.post(f"{ves}/{v1}/transfer", json={"liters": 400, "note": "смяна"}).json()
    assert t["vessels"][0]["level_l"] == 600 and t["vessels"][0]["poured_l"] == 400 and t["vessels"][0]["percent"] == 60
    assert t["level_l"] == 3400 and t["total_l"] == 5000
    t = client.post(f"{ves}/{v1}/transfer", json={"liters": 600}).json()
    assert [v["number"] for v in t["vessels"]] == [3] and t["level_l"] == 4000
    # новите съдове продължават номерата; махнатият съд не променя резервоара
    t = client.post(ves, json={"capacity_l": 200}).json()
    assert [v["number"] for v in t["vessels"]] == [3, 4] and t["total_l"] == 5200
    v4 = t["vessels"][1]["id"]
    t = client.post(f"{ves}/{v4}/remove", json={"note": "сгрешен"}).json()
    assert [v["number"] for v in t["vessels"]] == [3] and t["level_l"] == 4000 and t["total_l"] == 5000
    assert t["vessel_history"][0]["kind"] == "removed" and t["vessel_history"][0]["vessel"] == "№4"
    assert client.post(f"{ves}/{v4}/remove", json={}).status_code == 422
    # таблото и списъкът с колонки показват същото
    home = client.get("/api/admin/tanks").json()[0]
    assert home["total_l"] == 5000 and [v["number"] for v in home["vessels"]] == [3]
    dev = client.get("/api/admin/devices").json()[0]["tank"]
    assert dev["total_l"] == 5000 and dev["vessel_history"][0]["kind"] == "removed"
    # ново зададено ниво на резервоара не пипа съдовете
    t = client.post(tank, json={"kind": "level", "liters": 1500}).json()
    assert t["level_l"] == 1500 and t["vessels_l"] == 1000 and t["total_l"] == 2500


def test_vessels_limits_and_rights(client):
    login(client)
    ves = "/api/admin/devices/boz-1/vessels"
    assert client.post(ves, json={"capacity_l": 0, "count": 1}).status_code == 422
    assert client.post(ves, json={"capacity_l": 1000, "count": 51}).status_code == 422
    assert client.post("/api/admin/devices/nema/vessels", json={"capacity_l": 1000}).status_code == 404
    assert client.post(f"{ves}/999/transfer", json={}).status_code == 404
    # резервоарът още не е зададен: общата наличност е само съдовете
    t = client.post(ves, json={"capacity_l": 1000, "count": 2}).json()
    assert t["state"] == "unset" and t["level_l"] is None and t["total_l"] == 2000
    # съд, по-голям от целия резервоар, не може да се прелее наведнъж – само на части
    client.post("/api/admin/devices/boz-1/tank", json={"kind": "capacity", "liters": 600})
    vid = t["vessels"][0]["id"]
    assert client.post(f"{ves}/{vid}/transfer", json={}).status_code == 422
    r = client.post(f"{ves}/{vid}/transfer", json={"liters": 500})
    assert r.status_code == 200 and r.json()["level_l"] == 500 and r.json()["total_l"] == 2000
    login(client, "viewer", "viewer-pass-123")
    assert len(client.get("/api/admin/tanks").json()[0]["vessels"]) == 2
    assert client.post(ves, json={"capacity_l": 1000}).status_code == 403
    assert client.post(f"{ves}/{vid}/transfer", json={}).status_code == 403
    assert client.post(f"{ves}/{vid}/remove", json={}).status_code == 403


def test_vessels_count_in_days_left(client, device):
    login(client)
    add_card(client)
    device(transactions=[tx(liters=100, when=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat())])
    tank, ves = "/api/admin/devices/boz-1/tank", "/api/admin/devices/boz-1/vessels"
    client.post(tank, json={"kind": "capacity", "liters": 5000})
    client.post(tank, json={"kind": "level", "liters": 1000})
    t = client.post(ves, json={"capacity_l": 1000, "count": 2}).json()
    # 100 L на ден: само резервоарът стига за 10 дни, със съдовете – за 30
    assert t["avg_daily_l"] == 100 and t["days_left"] == 10 and t["total_l"] == 3000 and t["total_days_left"] == 30
