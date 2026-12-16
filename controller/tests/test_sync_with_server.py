"""Интеграция: истинската логика на колонката срещу истинския сървър (в паметта)."""
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "controller"))
sys.path.insert(0, str(ROOT / "server"))

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import insert  # noqa: E402

from adblue_station.config import Config  # noqa: E402
from adblue_station.store import Store  # noqa: E402
from adblue_station.sync import SyncClient  # noqa: E402
from app import cardstore, db, security  # noqa: E402
from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

KEY = "dev-key"


@pytest.fixture()
def world(tmp_path):
    app = create_app(Settings(database_url=f"sqlite:///{tmp_path / 'srv.db'}", cookie_secure=False))
    with app.state.engine.begin() as c:
        site = cardstore.get_or_create(c, db.sites, "Божурище")
        c.execute(insert(db.devices).values(id="boz-1", name="К1", site_id=site, key_hash=security.token_hash(KEY), active=True))
        for n, reg in (("0001193046", "CB7171CO"), ("0001000002", "CB8383OM")):
            cardstore.upsert_card(c, card_number=n, registration=reg, company="Транспрес Грийн", active=True, actor="t")
    client = TestClient(app)

    def post(url, body, headers):
        r = client.post(url.replace("http://srv", ""), json=body, headers=headers)
        r.raise_for_status()
        return r.json()

    cfg = Config(server_url="http://srv", device_key=KEY, db_path=str(tmp_path / "st.db"))
    store = Store(cfg.db_path)
    return app, store, SyncClient(cfg, store, lambda: {"t": 1}, post=post)


def tx(card="0001193046", liters=40.0):
    return {"id": str(uuid.uuid4()), "card": card, "registration": "CB7171CO",
            "started_at": "2026-12-10T08:00:00+00:00", "ended_at": "2026-12-10T08:02:00+00:00",
            "liters": liters, "pulses": round(liters * 94), "pulses_per_liter": 94.0,
            "stop_reason": "flow_ended", "flags": [], "status": "completed"}


def test_first_sync_downloads_cards(world):
    app, store, sync = world
    assert sync.sync_once() == 600
    assert store.card_count() == 2 and store.find_card("0001193046")["registration"] == "CB7171CO"


def test_outbox_uploaded_once(world):
    app, store, sync = world
    t = tx()
    store.close_session(t["id"], t)
    sync.sync_once()
    assert store.pending_count() == 0
    sync.sync_once()  # нищо повторно
    with app.state.engine.connect() as c:
        assert c.execute(db.transactions.select()).all().__len__() == 1


def test_blocked_card_removed_from_station(world):
    app, store, sync = world
    sync.sync_once()
    with app.state.engine.begin() as c:
        cardstore.upsert_card(c, card_number="0001000002", registration="CB8383OM", company="Транспрес Грийн",
                              active=False, actor="t")
    sync.sync_once()
    assert store.find_card("0001000002") is None and store.find_card("0001193046") is not None


def test_offline_keeps_outbox(world):
    app, store, sync = world
    t = tx()
    store.close_session(t["id"], t)

    def down(*a):
        raise OSError("няма връзка")
    real, sync.post = sync.post, down
    with pytest.raises(OSError):
        sync.sync_once()
    assert store.pending_count() == 1
    sync.post = real
    sync.sync_once()
    assert store.pending_count() == 0
