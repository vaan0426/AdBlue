"""Дневник: спрян ток/рестарт/срив, поправка на часа, четец, дисплей, мрежа, разходомер."""
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from test_station import CARD, Clock, run
from adblue_station.config import Config, DispenseCfg
from adblue_station.display import LogDisplay
from adblue_station.events import EventLog, Monitor, default_ifaces
from adblue_station.hal import MockHal
from adblue_station.station import Station
from adblue_station.store import Store


class T:
    """Монотонно време и стенен час, които могат да се разминат (както след спрян ток)."""
    def __init__(self):
        self.m, self.w = 100.0, datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)

    def go(self, s):
        self.m += s
        self.w += timedelta(seconds=s)


@pytest.fixture()
def env(tmp_path):
    t, store = T(), Store(str(tmp_path / "s.db"))
    return t, store, lambda boot="b1": EventLog(store, wall=lambda: t.w, clock=lambda: t.m, boot_id=boot)


def kinds(store):
    return [e["kind"] for e in store.pending_events()]


def test_start_types(env):
    t, store, make = env
    e = make(); e.started()
    t.go(60); make("b1").started()                       # същото пускане, без нормален край = срив
    t.go(60); e = make("b2"); e.started()                # ново пускане без нормален край = спрян ток
    e.alive(clean=True); e.alive()                       # късна проверка не изтрива „нормално спряна“
    e = make("b2"); e.started(); e.alive(clean=True)
    make("b3").started()
    assert kinds(store) == ["start", "program_crash", "power_loss", "program_restart", "reboot"]
    assert store.pending_events()[2]["data"]["last_alive"] == "2026-12-16T09:01:00+00:00"


def test_clock_fix_moves_and_resends_only_this_run(env):
    t, store, make = env
    make("b1").started()
    e = make("b2"); e.started()
    store.mark_events(store.pending_events())
    assert kinds(store) == []
    t.go(60); t.w += timedelta(seconds=382)
    e.check_clock(); e.check_clock()
    ev = store.pending_events()
    assert [x["kind"] for x in ev] == ["power_loss", "clock_fixed"]
    assert ev[0]["at"] == "2026-12-16T09:06:22+00:00" and ev[1]["data"]["seconds"] == 382


def test_event_fixed_while_sending_is_sent_again(env):
    t, store, make = env
    e = make(); e.add("rfid_lost", "error")
    sending = store.pending_events()
    store.shift_events(e.run_id, 60)
    store.mark_events(sending)
    assert kinds(store) == ["rfid_lost"]


def test_logging_never_breaks_the_station(env):
    t, store, make = env
    e = make(); store.add_event = lambda *a: 1 / 0
    e.add("x")


class Reader:
    connected = True


def test_monitor_devices_and_network(env):
    t, store, make = env
    s = {"disp": True, "routes": {"wlan0": 600, "wwan0": 700}, "thr": 0, "temp": 50, "cloud": True}
    last = {"d": t.m, "c": t.m}
    rd = Reader()
    m = Monitor(make(), reader=rd, display_last=lambda: last["d"], cloud_last=lambda: (last["c"], 300),
                routes=lambda: s["routes"], throttled=lambda: s["thr"], temp=lambda: s["temp"], free_mb=lambda: 9000,
                clock=lambda: t.m)

    def go(secs):
        for _ in range(int(secs // 5)):
            t.go(5)
            if s["disp"]:
                last["d"] = t.m
            if s["cloud"]:
                last["c"] = t.m
            m.step()
    go(300)
    assert kinds(store) == []
    rd.connected = False; go(10); rd.connected = True; go(10)
    assert kinds(store) == []                            # кратко прекъсване – без шум
    rd.connected = False; go(60); rd.connected = True; go(5)
    s["disp"] = False; go(120); s["disp"] = True; go(5)
    s["routes"] = {"wwan0": 700}; go(60)                 # Wi-Fi пада -> 4G
    s["routes"] = {}; s["cloud"] = False; go(400)
    s["routes"] = {"wlan0": 600, "wwan0": 700}; s["cloud"] = True; go(60)
    s["thr"] = 0x10001; go(60); s["thr"] = 0x10000; go(120)
    s["temp"] = 85; go(180); s["temp"] = 60; go(60)
    assert kinds(store) == ["rfid_lost", "rfid_ok", "display_lost", "display_ok", "net_switch", "net_lost", "sim_lost",
                            "cloud_lost", "net_ok", "sim_ok", "cloud_ok", "net_switch", "undervoltage",
                            "undervoltage_ok", "hot", "hot_ok"]


def test_failed_check_does_not_stop_the_others(env):
    t, store, make = env
    rd = Reader(); rd.connected = False
    m = Monitor(make(), reader=rd, routes=lambda: 1 / 0, throttled=lambda: 1 / 0, temp=lambda: 1 / 0, clock=lambda: t.m)
    for _ in range(5):
        t.go(5); m.step()
    assert kinds(store) == ["rfid_lost"]


def test_default_ifaces():
    txt = ("Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
           "wlan0\t00000000\t0121A8C0\t0003\t0\t0\t600\t00000000\t0\t0\t0\n"
           "wwan0\t00000000\t4E69C60A\t0003\t0\t0\t700\t00000000\t0\t0\t0\n"
           "wlan0\t0021A8C0\t00000000\t0001\t0\t0\t600\t00FFFFFF\t0\t0\t0\n")
    assert default_ifaces(txt) == {"wlan0": 600, "wwan0": 700}


def test_station_flow_events(tmp_path):
    cfg = Config(db_path=str(tmp_path / "s.db"), hal="mock", dispense=DispenseCfg(pulses_per_liter=94.0))
    store = Store(cfg.db_path)
    store.apply_cards({"rev": 1, "full": True, "upsert": [{"card": CARD, "registration": "CB7171CO"}], "remove": []})
    clock, hal, got = Clock(), MockHal(), []
    st = Station(cfg, hal, store, LogDisplay(), clock=clock, wall=clock.wall, event=lambda k, l="info", **d: got.append((k, l, d)))
    for _ in range(3):
        st.on_card(CARD); run(st, clock, 30)
    assert [g[0] for g in got] == ["no_flow", "no_flow", "flow_sensor_suspect"]
    st.on_card(CARD); hal.inject(94); run(st, clock, 20)
    assert st.no_flow_streak == 0 and len(got) == 3      # нормално зареждане – без събитие
    st.on_card("0009999999")
    assert got[-1][0] == "card_rejected"
    got.clear()
    for _ in range(20):
        hal.inject(1); run(st, clock, 10)
    assert [g[0] for g in got] == ["uncommanded_flow"]   # обобщено, не на всеки импулс


def test_all_kinds_known_by_central():
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "server"))
    from app.events import KINDS
    src = "".join((root / "controller/adblue_station" / f).read_text("utf-8") for f in ("events.py", "station.py", "__main__.py"))
    used = set(re.findall(r'(?:\.add|\.event)\("(\w+)"', src)) | {x for p in re.findall(r'Watch\(ev, "(\w+)", "(\w+)"', src) for x in p}
    used |= {"power_loss", "reboot", "program_crash", "program_restart", "implausible_flow", "pulse_loss", "max_liters", "max_time", "pump_duty_limit"}
    assert used - set(KINDS) == set()

def test_io_and_power_status(tmp_path):
    cfg = Config(db_path=str(tmp_path / "s.db"), hal="mock", dispense=DispenseCfg(pulses_per_liter=94.0))
    store = Store(cfg.db_path)
    store.apply_cards({"rev": 1, "full": True, "upsert": [{"card": CARD, "registration": "CB7171CO"}], "remove": []})
    clock, hal = Clock(), MockHal()
    st = Station(cfg, hal, store, LogDisplay(), clock=clock, wall=clock.wall)
    io = st.status()["io"]
    assert io["relays"] == [False, False] and not io["pump_expected"] and io["pulses"] == 0 and io["pulse_at"] is None
    st.on_card(CARD); hal.inject(94); st.tick()
    io = st.status()["io"]
    assert io["relays"] == [True, True] and io["pump_expected"] and io["pulses"] == 94 and io["pulse_at"] and io["pump_on_at"]
    run(st, clock, 30)
    io = st.status()["io"]
    assert io["relays"] == [False, False] and not io["pump_expected"] and io["pump_off_at"] > io["pump_on_at"]
    again = Station(cfg, MockHal(), store, LogDisplay(), clock=clock, wall=clock.wall).status()["io"]
    assert again["pump_off_at"] == io["pump_off_at"] and again["pulse_at"] == io["pulse_at"] and again["pulses"] == 0

    def broken():
        raise OSError("gpio")
    hal.relays = broken
    assert "relays" not in st.status()["io"]             # статусът минава и при грешка в четенето

    store.put("alive", {"at": "2026-12-16T08:00:00+00:00", "boot_id": "old", "clean": False})
    ev = EventLog(store, boot_id="new"); ev.started()
    m = Monitor(ev, db_path=cfg.db_path, routes=dict, throttled=lambda: 0x10001, temp=lambda: 40, free_mb=lambda: 9999)
    m.step()
    p = m.power_status()
    assert p["low_now"] and p["low_seen"] and p["last_loss"] == "2026-12-16T08:00:00+00:00"
