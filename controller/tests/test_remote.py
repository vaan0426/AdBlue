"""Отдалечен достъп при нужда: отваря се само без зареждане, затваря се сам при изтичане и при старт."""
import json
from datetime import datetime, timedelta, timezone

from adblue_station.remote import MAX_OPEN, RemoteAccess


class Fake:
    def __init__(self):
        self.calls, self.busy, self.fail = [], False, None
        self.t = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
        self.sessions = 0

    def run(self, action):
        if self.fail:
            raise RuntimeError(self.fail)
        self.calls.append(action)
        return json.dumps({"ssh_sessions": self.sessions, "ssh_from": ["100.64.0.2"] if self.sessions else []})

    def remote(self):
        return RemoteAccess(["x"], busy_fn=lambda: self.busy, now_fn=lambda: self.t, run=self.run)


def iso(t):
    return t.isoformat()


def test_disabled_without_command():
    r = RemoteAccess([], busy_fn=lambda: False)
    r.close_on_start(); r.set_until("2099-01-01T00:00:00+00:00")
    assert r.status() == {"available": False}


def test_closes_on_start():
    f = Fake(); r = f.remote()
    r.close_on_start()
    assert f.calls == ["off"]


def test_opens_and_closes_by_central():
    f = Fake(); r = f.remote()
    r.set_until(iso(f.t + timedelta(hours=2)))
    assert f.calls == ["on", "status"] and r.status()["active"] is True
    r.set_until(None)  # „Затвори“ в уеб системата
    assert f.calls[-1] == "off" and r.status()["active"] is False


def test_waits_while_fueling():
    f = Fake(); r = f.remote()
    f.busy = True
    r.set_until(iso(f.t + timedelta(hours=1)))
    assert "on" not in f.calls and r.status()["error"] == "чака края на зареждането"
    f.busy = False
    r.tick()
    assert f.calls[0] == "on" and r.status()["error"] == ""


def test_closes_itself_on_expiry_without_central():
    f = Fake(); r = f.remote()
    r.set_until(iso(f.t + timedelta(hours=1)))
    f.t += timedelta(minutes=61)  # няма връзка с централата – само собственият часовник
    r.tick()
    assert f.calls[-1] == "off" and r.status()["active"] is False and r.status()["until"] is None


def test_never_longer_than_max():
    f = Fake(); r = f.remote()
    r.set_until(iso(f.t + timedelta(days=30)))
    assert r.until == f.t + MAX_OPEN
    f.t += MAX_OPEN + timedelta(seconds=1)
    r.tick()
    assert r.status()["active"] is False


def test_reports_logins_and_errors():
    f = Fake(); r = f.remote()
    r.set_until(iso(f.t + timedelta(hours=1)))
    f.sessions = 1
    r.tick()
    st = r.status()
    assert st["ssh_sessions"] == 1 and st["ssh_from"] == ["100.64.0.2"]
    f.fail = "tailscale не е инсталиран"
    f.t += timedelta(hours=2)
    r.tick()  # затварянето не успява – остава „активен“ и опитва пак
    assert r.status()["active"] is True and "tailscale" in r.status()["error"]
    f.fail = None
    r.tick()
    assert r.status()["active"] is False and r.status()["error"] == ""


def test_bad_until_ignored():
    f = Fake(); r = f.remote()
    r.set_until("глупост")
    assert f.calls == [] and r.status()["active"] is False
