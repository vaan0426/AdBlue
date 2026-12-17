import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adblue_station.config import Config, DispenseCfg  # noqa: E402
from adblue_station.display import LogDisplay  # noqa: E402
from adblue_station.hal import MockHal  # noqa: E402
from adblue_station.station import State, Station  # noqa: E402
from adblue_station.store import Store  # noqa: E402

K = 94.0
CARD, REG = "0001193046", "CB7171CO"


class Clock:
    def __init__(self):
        self.t = 1000.0
        self.wall0 = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def wall(self):
        return self.wall0 + timedelta(seconds=self.t - 1000.0)


@pytest.fixture()
def env(tmp_path):
    cfg = Config(db_path=str(tmp_path / "s.db"), hal="mock", dispense=DispenseCfg(pulses_per_liter=94.0))
    store = Store(cfg.db_path)
    store.apply_cards({"rev": 1, "full": True, "upsert": [{"card": CARD, "registration": REG, "company": "ТГ"}], "remove": []})
    clock, hal = Clock(), MockHal()

    def make():
        return Station(cfg, hal, store, LogDisplay(), clock=clock, wall=clock.wall)

    return cfg, store, hal, clock, make


def run(st, clock, seconds, lpm=0.0, step=0.1):
    """Симулира време; при lpm>0 подава импулси с този дебит."""
    acc = 0.0
    for _ in range(int(round(seconds / step))):
        clock.t += step
        if lpm:
            acc += lpm / 60 * K * step
            n = int(acc)
            acc -= n
            st.hal.inject(n)
        st.tick()


def outbox(store):
    return store.pending()


def test_pump_off_at_start(env):
    cfg, store, hal, clock, make = env
    hal.pump_on = True
    make()
    assert hal.pump_on is False


def test_unknown_card_no_pump(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card("0009999999")
    assert hal.pump_on is False and st.state == State.IDLE
    assert st.recent_rejects[-1]["reason"] == "unknown_or_blocked"


def test_normal_fill(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card(CARD)
    assert hal.pump_on and st.state == State.AUTHORIZED
    run(st, clock, 5)                   # шофьорът взема пистолета (под 10 s)
    run(st, clock, 60, lpm=34)          # 34 L за минута
    assert st.state == State.DISPENSING
    run(st, clock, cfg.dispense.flow_end_s + 0.5)  # пистолетът спира сам, няма поток
    assert hal.pump_on is False
    run(st, clock, cfg.dispense.settle_s + 0.5)
    assert st.state == State.IDLE
    tx = outbox(store)[0]
    assert tx["registration"] == REG and tx["status"] == "completed" and tx["stop_reason"] == "flow_ended"
    assert tx["liters"] == pytest.approx(34, abs=0.05)
    assert tx["pulses"] == round(tx["liters"] * K)


def test_no_flow_timeout_records_zero(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card(CARD)
    run(st, clock, cfg.dispense.auth_timeout_s + 0.5)
    assert hal.pump_on is False
    run(st, clock, cfg.dispense.settle_s + 0.5)
    tx = outbox(store)[0]
    assert tx["status"] == "no_flow" and tx["liters"] == 0 and tx["stop_reason"] == "no_flow_timeout"


def test_user_rule_10s_without_pulses(env):
    """Изискване: 20 s до първия импулс, 10 s след последния -> помпата (фаза + нула) спира."""
    cfg, store, hal, clock, make = env
    assert cfg.dispense.auth_timeout_s == 20 and cfg.dispense.flow_end_s == 10
    st = make()
    st.on_card(CARD)
    run(st, clock, 19.5)
    assert hal.pump_on is True                     # 19.5 s без поток – още чака
    run(st, clock, 0.6)
    assert hal.pump_on is False and st.s.stop_reason == "no_flow_timeout"  # 20 s – спря
    run(st, clock, 5)

    st.on_card(CARD)
    run(st, clock, 20, lpm=34)                     # налива
    run(st, clock, 9.5)
    assert hal.pump_on is True                     # пауза 9.5 s – още работи
    run(st, clock, 0.6)
    assert hal.pump_on is False and st.s.stop_reason == "flow_ended"


def test_max_time_5_minutes(env):
    """Старата система: MAXREFUEL_T = 300 s – помпата спира след 5 мин, дори при бавен поток."""
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card(CARD)
    while hal.pump_on and clock() < 2000:
        run(st, clock, 1.0, lpm=10, step=0.1)
    assert st.s.stop_reason == "max_time"
    assert clock() - 1000 == pytest.approx(300, abs=1.5)


def test_residual_pulses_after_stop_are_counted(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card(CARD)
    run(st, clock, 30, lpm=34)
    hal.stop_pressed = True
    st.tick()
    hal.stop_pressed = False
    assert hal.pump_on is False and st.state == State.STOPPING
    hal.inject(47)                       # 0.5 L изтичат след спирането
    run(st, clock, cfg.dispense.settle_s + 0.5)
    tx = outbox(store)[0]
    assert tx["stop_reason"] == "stop_button"
    assert tx["liters"] == pytest.approx(17.0 + 0.5, abs=0.05)


def test_stop_release_does_not_restart(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card(CARD)
    hal.stop_pressed = True
    st.tick()
    hal.stop_pressed = False
    run(st, clock, 10)
    assert hal.pump_log[-1] is False and True not in hal.pump_log[hal.pump_log.index(True) + 1:]


def test_same_card_again_stops(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card(CARD)
    run(st, clock, 5, lpm=34)
    st.on_card(CARD)
    assert hal.pump_on is False and st.s.stop_reason == "card_again"


def test_max_liters(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card(CARD)
    while hal.pump_on:                   # наливане докато колонката спре помпата
        run(st, clock, 0.1, lpm=34)
    run(st, clock, cfg.dispense.settle_s + 0.5)
    tx = outbox(store)[0]
    assert tx["stop_reason"] == "max_liters" and tx["liters"] == pytest.approx(cfg.dispense.max_liters, abs=1)


def test_implausible_flow_stops(env):
    """Смущения по кабела (старата система: до 572 L) -> спиране и маркировка."""
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card(CARD)
    run(st, clock, 5, lpm=200)
    assert hal.pump_on is False
    run(st, clock, cfg.dispense.settle_s + 0.5)
    tx = outbox(store)[0]
    assert tx["stop_reason"] == "implausible_flow" and "implausible_flow" in tx["flags"]


def test_pulse_loss_stops(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card(CARD)
    run(st, clock, 5, lpm=34)
    hal.inject(10, lost=3)
    st.tick()
    assert hal.pump_on is False and st.s.stop_reason == "pulse_loss"


def test_uncommanded_flow_counted(env):
    cfg, store, hal, clock, make = env
    st = make()
    hal.inject(50)
    st.tick()
    assert st.uncommanded_pulses == 50 and hal.pump_on is False


def test_pump_duty_20_20(env):
    cfg, store, hal, clock, make = env
    st = make()
    # няколко поредни зареждания, общо > 20 мин работа на помпата
    for _ in range(30):
        if st.duty.locked_for(clock()) > 0:
            break
        st.on_card(CARD)
        run(st, clock, 60, lpm=30)        # 30 L/min * 60 s
        run(st, clock, cfg.dispense.flow_end_s + cfg.dispense.settle_s + 1)
    assert st.duty.locked_for(clock()) > 0
    st.on_card(CARD)
    assert hal.pump_on is False and st.recent_rejects[-1]["reason"] == "pump_rest"
    run(st, clock, cfg.duty.min_off_s + 1, step=1.0)
    st.on_card(CARD)
    assert hal.pump_on is True


def test_power_loss_recovery(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card(CARD)
    run(st, clock, 20, lpm=34)           # ~11 L, после токът спира (без finalize)
    del st
    st2 = make()                          # рестарт
    assert hal.pump_on is False and st2.state == State.IDLE
    tx = outbox(store)[0]
    assert tx["status"] == "interrupted" and "power_loss" in tx["flags"]
    assert tx["liters"] == pytest.approx(11.3, abs=0.6)
    assert st2.duty.locked_for(clock()) > 0   # помпата трябва да почине след неясно състояние
    st2.on_card(CARD)
    assert hal.pump_on is False


def test_card_formats_accepted(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card("1193046")                 # без водещи нули
    assert hal.pump_on is True


def test_pump_countdown(env):
    """Обратен брояч: оставаща работа до почивка и оставаща почивка (за дисплея и централата)."""
    cfg, store, hal, clock, make = env
    st = make()
    assert st.hmi()["pump_work_left_s"] == cfg.duty.max_on_s and st.hmi()["pump_rest_s"] == 0
    st.on_card(CARD)
    run(st, clock, 60, lpm=30)
    left = st.hmi()["pump_work_left_s"]
    assert cfg.duty.max_on_s - 62 <= left <= cfg.duty.max_on_s - 59
    while st.duty.locked_for(clock()) == 0:          # пълни, докато защитата спре помпата
        if st.state == State.IDLE:
            st.on_card(CARD)
        run(st, clock, 30, lpm=30)
    run(st, clock, cfg.dispense.settle_s + 1)
    h = st.hmi()
    assert h["pump_work_left_s"] == 0 and 0 < h["pump_rest_s"] <= cfg.duty.min_off_s
    assert h["msg"] == "pump_rest"                  # съобщението стои през цялата почивка
    assert st.status()["pump_rest_s"] > 0 and st.status()["duty_min_off_s"] == round(cfg.duty.min_off_s)
    run(st, clock, cfg.duty.min_off_s + 1, step=1.0)
    h = st.hmi()
    assert h["pump_rest_s"] == 0 and h["pump_work_left_s"] == cfg.duty.max_on_s and h["msg"] is None


def test_flow_seconds_in_transaction(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card(CARD)
    run(st, clock, 5)                      # чакане преди потока – не се брои
    run(st, clock, 60, lpm=30)             # 60 s поток
    run(st, clock, cfg.dispense.flow_end_s + cfg.dispense.settle_s + 1)
    tx = outbox(store)[0]
    assert tx["flow_s"] == pytest.approx(60, abs=0.5)
    assert tx["liters"] / tx["flow_s"] * 60 == pytest.approx(30, rel=0.03)
