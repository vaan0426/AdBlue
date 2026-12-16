import importlib.util
import json
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

from adblue_station.backup import DataBackup
from adblue_station.store import Store

F = Path(__file__).resolve().parents[1] / "deploy" / "adblue-config"
RAW = {"device_key": "taen-klyuch", "server_url": "https://x", "gpio": {"pump_pins": [5, 6]},
       "dispense": {"pulses_per_liter": 94.0, "max_duration_s": 600}, "duty": {"max_on_s": 600, "min_off_s": 60}}
CAL = {"pulses_per_liter": 93.9, "id": "cal-1"}


@pytest.fixture()
def store(tmp_path):
    return Store(str(tmp_path / "s.db"))


def test_payload_only_when_wanted_and_without_secrets(store):
    b = DataBackup(store, RAW); woke = []
    b.wake = lambda: woke.append(1)
    h = b.payload()["backup_hash"]
    assert "backup" not in b.payload()
    b.on_reply({"backup_want": True}); b.on_reply({"backup_want": True})
    p = b.payload()
    assert woke == [1] and set(p["backup"]["settings"]) == {"dispense", "duty"}
    assert "taen" not in json.dumps(p) and "gpio" not in json.dumps(p)
    b.on_reply({"backup_want": False})
    assert "backup" not in b.payload()
    store.put("calibration", CAL)
    assert b.payload()["backup_hash"] != h


def test_restore(store):
    calls = []
    b = DataBackup(store, RAW, run=lambda a, d: calls.append((a, d)) or {"ok": True, "restart": True})
    store.put("cards_rev", 55)
    same = {"calibration": CAL, "settings": b.settings}
    assert b.restore(same) == {"ok": True, "restart": False} and calls == []
    assert store.get("calibration") == CAL and store.get("cards_rev") == 0
    other = {"calibration": None, "settings": {**b.settings, "duty": {"max_on_s": 1200, "min_off_s": 1200}}}
    assert b.restore(other) == {"ok": True, "restart": True} and calls[0][0] == "restore"
    assert store.get("calibration") == {}


def test_restore_refused(store):
    store.put("calibration", CAL)
    new = {"calibration": {"pulses_per_liter": 50, "id": "x"}, "settings": {"duty": {"max_on_s": 9e9}}}
    b = DataBackup(store, RAW, run=lambda a, d: {"ok": False, "error": "граници"})
    assert b.restore(new)["error"] == "граници" and store.get("calibration") == CAL   # нищо не е пипнато
    assert not b.restore({"calibration": {"pulses_per_liter": 0, "id": "x"}})["ok"]
    waits = []
    b = DataBackup(store, RAW, busy_fn=lambda: True, sleep=waits.append)
    assert "зарежда" in b.restore(new)["error"] and len(waits) == 100


@pytest.fixture()
def tool(tmp_path, monkeypatch):
    loader = SourceFileLoader("adblue_config", str(F))
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader("adblue_config", loader)) if _has_pwd() else None
    if m is None:
        import sys, types
        monkeypatch.setitem(sys.modules, "pwd", types.SimpleNamespace(getpwnam=lambda n: types.SimpleNamespace(pw_gid=0)))
        m = importlib.util.module_from_spec(importlib.util.spec_from_loader("adblue_config", loader))
    loader.exec_module(m)
    m.CFG = tmp_path / "config.json"
    m.CFG.write_text(json.dumps(RAW), encoding="utf-8")
    monkeypatch.setattr(m.os, "chown", lambda *a: None, raising=False)
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    return m


def _has_pwd():
    return importlib.util.find_spec("pwd") is not None


def test_tool_restore_changes_only_sections(tool):
    done = []
    tool.schedule = done.append
    assert tool.restore({"duty": {"max_on_s": 1200, "min_off_s": 1200}}) == {"ok": True, "restart": True}
    d = json.loads(tool.CFG.read_text("utf-8"))
    assert d["duty"]["max_on_s"] == 1200 and d["device_key"] == "taen-klyuch" and d["gpio"] == RAW["gpio"] and len(done) == 1
    assert tool.restore({"duty": {"max_on_s": 1200, "min_off_s": 1200}}) == {"ok": True, "restart": False}


@pytest.mark.parametrize("bad", [{"gpio": {"pump_pins": [1]}}, {"duty": {"max_on_s": 99999}}, {"duty": {"x": 1}},
                                 {"dispense": {"pulses_per_liter": "94"}}, {"calibration": {"cards": ["1; rm"]}}, {"device_key": "x"}])
def test_tool_rejects(tool, bad):
    before = tool.CFG.read_text("utf-8")
    with pytest.raises(ValueError):
        tool.restore(bad)
    assert tool.CFG.read_text("utf-8") == before


def test_tool_rolls_back_when_program_fails(tool):
    old = tool.CFG.with_name("old"); old.write_text(json.dumps(RAW), encoding="utf-8")
    tool.CFG.write_text(json.dumps({**RAW, "duty": {"max_on_s": 61}}), encoding="utf-8")
    calls = []
    tool.busy = lambda db: False
    tool.systemctl = lambda *a: calls.append(a) or (3 if a[0] == "is-active" else 0)
    with pytest.raises(SystemExit):
        tool.restart(str(old))
    assert json.loads(tool.CFG.read_text("utf-8")) == RAW and [c[0] for c in calls] == ["restart", "is-active", "restart"]


def test_real_bozhurishte_sections_pass_limits(tool):
    f = F.parent / "config.bozhurishte.json"
    if not f.exists():
        pytest.skip("частен файл")
    d = json.loads(f.read_text("utf-8"))
    tool.check({k: d[k] for k in ("dispense", "duty", "calibration")})
