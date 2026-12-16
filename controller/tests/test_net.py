import importlib.util
import json
import threading
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

from adblue_station.net import NetAdmin

F = Path(__file__).resolve().parents[1] / "deploy" / "adblue-net"


@pytest.fixture()
def tool(tmp_path, monkeypatch):
    loader = SourceFileLoader("adblue_net", str(F))
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader("adblue_net", loader))
    loader.exec_module(m)
    m.DIR = tmp_path
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    return m


def fake(m, up=0, http="200", before="--"):
    calls = []

    def run(*a, timeout=60):
        calls.append(a)
        j = " ".join(a)
        if "wifi list" in j:
            return 0, "Net\\: 1:40:WPA2:5:\nNet\\: 1:70:WPA2:44:\nFirm:60:WPA2 802.1X:1:\nFree:20::1:\n:90:WPA2:1:\n", ""
        if "DEVICE,STATE,CONNECTION" in j:
            return 0, f"wlan0:{'disconnected' if before == '--' else 'connected'}:{before}\nwwan0:connected:adblue-4g\n", ""
        if "con up" in j and "adblue-wifi-" in j:
            return up, "", "Error: Secrets were required, but not provided." if up else ""
        if a[0] == "curl":
            return 0, http, ""
        return 0, "", ""
    m.run = run
    return calls


URL = "https://x.example/healthz"


def test_scan_merges_and_parses(tool):
    fake(tool)
    n = tool.networks()
    assert [(x["ssid"], x["signal"], x["security"], x["band"]) for x in n] == [
        ("Net: 1", 70, "psk", "5"), ("Firm", 60, "enterprise", "2.4"), ("Free", 20, "open", "2.4")]


def test_connect_ok_keeps_profile(tool, tmp_path):
    calls = fake(tool)
    assert tool.connect({"ssid": "Net: 1", "password": "pa ss\\word", "check_url": URL}) == {"ok": True}
    t = next(tmp_path.glob("*.nmconnection")).read_text()
    assert "psk=pa\\sss\\\\word\n" in t and "ssid=78;101;116;58;32;49;\n" in t
    assert not any("pa ss" in " ".join(c) for c in calls)            # паролата не минава през аргументи


@pytest.mark.parametrize("kw,err", [({"up": 4}, "грешна парола"), ({"http": "000"}, "няма достъп до централата")])
def test_connect_failure_rolls_back(tool, tmp_path, kw, err):
    calls = fake(tool, before="netplan-wlan0-Data.2", **kw)
    r = tool.connect({"ssid": "Net: 1", "password": "12345678", "check_url": URL})
    assert not r["ok"] and err in r["error"] and list(tmp_path.iterdir()) == []
    assert any("con up id netplan-wlan0-Data.2" in " ".join(c) for c in calls)   # връща предишната мрежа
    assert not any("adblue-4g" in " ".join(c) or "wwan" in " ".join(c) for c in calls)


def test_failed_change_restores_old_password(tool, tmp_path):
    fake(tool); tool.connect({"ssid": "Net: 1", "password": "dobra-parola", "check_url": URL})
    fake(tool, up=4); tool.connect({"ssid": "Net: 1", "password": "greshna-parola", "check_url": URL})
    assert "dobra-parola" in next(tmp_path.glob("*.nmconnection")).read_text()


@pytest.mark.parametrize("d", [{"ssid": "a\nb", "password": "12345678"}, {"ssid": "Net: 1", "password": "x"},
                               {"ssid": "Firm", "password": "12345678"}, {"ssid": "Net: 1", "password": "1234567\n8"},
                               {"ssid": ""}, {"ssid": "я" * 17, "password": "12345678"}])
def test_bad_input_rejected(tool, tmp_path, d):
    fake(tool)
    with pytest.raises(ValueError):
        tool.connect({**d, "check_url": URL})
    assert list(tmp_path.iterdir()) == []


def test_error_texts(tool):
    hint = "\nHint: use 'journalctl -xe' to get more details."
    assert tool.why("Error: Connection activation failed: The Wi-Fi network could not be found" + hint) == "мрежата не се вижда от контролера"
    assert tool.why("Error: Connection activation failed: Secrets were required, but not provided" + hint) == "грешна парола"
    assert tool.why("Error: X" + hint) == "не се свърза: Error: X"


def test_forget_only_own(tool):
    fake(tool)
    with pytest.raises(ValueError):
        tool.forget({"ssid": "Data.2"})


def test_net_admin_runs_once_and_reports(caplog):
    caplog.set_level("INFO")
    got, woke = [], threading.Event()

    def run(action, data=None):
        got.append((action, data))
        return {"via": "wwan0"} if action == "status" else {"ok": True}
    n = NetAdmin(["x"], "https://c/", run=run, wake=woke.set)
    stop = threading.Event()
    threading.Thread(target=n.loop, args=(stop,), daemon=True).start()
    c = {"id": "1", "kind": "wifi_connect", "data": {"ssid": "A", "password": "taina-123"}}
    n.on_reply({"commands": [c]}); n.on_reply({"commands": [c]})      # повторение на същата команда
    assert woke.wait(5); time.sleep(0.1); stop.set()
    assert [g for g in got if g[0] == "connect"] == [("connect", {"ssid": "A", "password": "taina-123", "check_url": "https://c/healthz"})]
    assert n.results() == [{"id": "1", "ok": True}] and n.status()["via"] == "wwan0"
    assert "taina" not in caplog.text + json.dumps(n.results())
    n.on_reply({"commands_done": ["1"]})
    assert n.results() == []


def test_disabled_ignores_commands():
    n = NetAdmin([])
    n.on_reply({"commands": [{"id": "1", "kind": "wifi_scan"}]})
    assert n._q.empty() and n.status() == {"available": False}
