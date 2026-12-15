import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import cardstore, db, security  # noqa: E402
from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

DEVICE_KEY = "device-test-key"
API_KEY = "api-test-key"


@pytest.fixture()
def app(tmp_path):
    a = create_app(Settings(database_url=f"sqlite:///{tmp_path / 't.db'}", cookie_secure=False))
    with a.state.engine.begin() as c:
        site = cardstore.get_or_create(c, db.sites, "Божурище")
        c.execute(insert(db.devices).values(id="boz-1", name="Колонка 1", site_id=site,
                                            key_hash=security.token_hash(DEVICE_KEY), active=True))
        c.execute(insert(db.api_clients).values(id="erp", name="ERP", key_hash=security.token_hash(API_KEY), active=True))
        c.execute(insert(db.users).values(username="admin", password_hash=security.hash_password("admin-pass-123"), role="admin", active=True))
        c.execute(insert(db.users).values(username="viewer", password_hash=security.hash_password("viewer-pass-123"), role="viewer", active=True))
    return a


@pytest.fixture()
def client(app):
    return TestClient(app)


@pytest.fixture()
def device(client):
    def sync(**body):
        return client.post("/api/device/v1/sync", json=body, headers={"Authorization": f"Bearer {DEVICE_KEY}"})
    return sync


def login(client, user="admin", pw="admin-pass-123"):
    r = client.post("/api/admin/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return client
