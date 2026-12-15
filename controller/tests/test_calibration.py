import pytest

from test_station import CARD, Clock, K, run  # noqa: F401 – общи помощници

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adblue_station.config import CalibrationCfg, Config, DispenseCfg  # noqa: E402
from adblue_station.display import LogDisplay  # noqa: E402
from adblue_station.hal import MockHal  # noqa: E402
from adblue_station.station import State, Station  # noqa: E402
from adblue_station.store import Store  # noqa: E402

CAL_CARD = "0000000777"


@pytest.fixture()
def env(tmp_path):
    cfg = Config(db_path=str(tmp_path / "s.db"), hal="mock", dispense=DispenseCfg(pulses_per_liter=94.0),
                 calibration=CalibrationCfg(cards=[{"card": CAL_CARD, "name": "Калибровка Иван"}]))
    store = Store(cfg.db_path)
    store.apply_cards({"rev": 1, "full": True, "upsert": [{"card": CARD, "registration": "CB2652CO", "company": "ТГ"}], "remove": []})
    clock, hal = Clock(), MockHal()

    def make():
        return Station(cfg, hal, store, LogDisplay(), clock=clock, wall=clock.wall)

    return cfg, store, hal, clock, make


def calibrate_fill(st, hal, clock, cfg, pulses):
    """Налива точно `pulses` импулса в еталонния съд и стига до екрана с + / −."""
    st.on_card(CAL_CARD)
    assert hal.pump_on and st.s.calibration
    st.hal.inject(pulses)
    run(st, clock, 0.1)
    run(st, clock, cfg.dispense.flow_end_s + cfg.dispense.settle_s + 1)
    assert st.state == State.CAL_ADJUST and hal.pump_on is False


def test_calibration_plus_ok_changes_k_and_persists(env):
    cfg, store, hal, clock, make = env
    st = make()
    calibrate_fill(st, hal, clock, cfg, 1880)          # при k=94 -> отчита 20.00 L
    assert st.hmi()["cal_measured"] == 20.00
    for _ in range(40):                                 # в съда реално има 20.40 L
        st.on_button("plus")
    assert st.hmi()["cal_target"] == 20.40
    st.on_button("ok")
    assert st.state == State.IDLE
    assert st.k == pytest.approx(1880 / 20.40, rel=1e-4)   # 92.157 имп/L

    st2 = make()                                        # рестарт: калибрацията е запазена
    assert st2.k == pytest.approx(92.157, abs=0.01)
    hist = store.get("calibration_history")
    assert len(hist) == 1 and hist[0]["previous"] == K and hist[0]["reference_l"] == 20.40
    assert hist[0]["by"] == "Калибровка Иван" and hist[0]["card"] == CAL_CARD

    # следващо зареждане ползва новия коефициент: 1880 импулса = 20.40 L
    st2.on_card(CARD)
    st2.hal.inject(1880)
    run(st2, clock, 0.1)
    run(st2, clock, cfg.dispense.flow_end_s + cfg.dispense.settle_s + 1)
    tx = [t for t in store.pending() if t["status"] == "completed"][0]
    assert tx["liters"] == pytest.approx(20.40, abs=0.01) and tx["calibration_id"].startswith("cal-")


def test_calibration_fill_recorded_as_calibration(env):
    cfg, store, hal, clock, make = env
    st = make()
    calibrate_fill(st, hal, clock, cfg, 940)
    tx = store.pending()[0]
    assert tx["status"] == "calibration" and "calibration" in tx["flags"]


def test_big_steps_and_minus(env):
    cfg, store, hal, clock, make = env
    st = make()
    calibrate_fill(st, hal, clock, cfg, 1880)
    st.on_button("minus_big"); st.on_button("minus_big"); st.on_button("minus")
    assert st.hmi()["cal_target"] == 19.79


def test_cancel_keeps_old_k(env):
    cfg, store, hal, clock, make = env
    st = make()
    calibrate_fill(st, hal, clock, cfg, 1880)
    st.on_button("plus_big")
    st.on_button("cancel")
    assert st.state == State.IDLE and st.k == K


def test_too_big_correction_rejected(env):
    cfg, store, hal, clock, make = env
    st = make()
    calibrate_fill(st, hal, clock, cfg, 1880)           # 20.00 L
    for _ in range(50):
        st.on_button("plus_big")                        # 25.00 L -> 25% промяна
    st.on_button("ok")
    assert st.state == State.CAL_ADJUST and st.k == K   # не е приета, остава на екрана


def test_timeout_without_action(env):
    cfg, store, hal, clock, make = env
    st = make()
    calibrate_fill(st, hal, clock, cfg, 1880)
    run(st, clock, cfg.calibration.adjust_timeout_s + 1, step=1.0)
    assert st.state == State.IDLE and st.k == K


def test_cards_ignored_while_adjusting(env):
    cfg, store, hal, clock, make = env
    st = make()
    calibrate_fill(st, hal, clock, cfg, 1880)
    st.on_card(CARD)
    assert hal.pump_on is False and st.state == State.CAL_ADJUST


def test_no_flow_calibration_goes_idle(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card(CAL_CARD)
    run(st, clock, cfg.dispense.auth_timeout_s + cfg.dispense.settle_s + 1)
    assert st.state == State.IDLE and st.k == K


def test_buttons_ignored_outside_calibration(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_button("plus"); st.on_button("ok")
    assert st.state == State.IDLE and st.k == K


def test_stop_button_from_display(env):
    cfg, store, hal, clock, make = env
    st = make()
    st.on_card(CARD)
    st.on_button("stop")
    assert hal.pump_on is False and st.s.stop_reason == "stop_button"


def test_calibration_card_from_central(env):
    """Карта, отбелязана като „калибровъчна“ в уеб системата, идва със синхронизацията и пуска калибрация."""
    cfg, store, hal, clock, make = env
    store.apply_cards({"rev": 2, "full": False, "remove": [], "upsert": [
        {"card": "0001000077", "registration": "KALIBROVKA", "company": "", "kind": "calibration", "name": "Петър"}]})
    st = make()
    st.on_card("0001000077")
    assert hal.pump_on and st.s.calibration and st.s.company == "Петър"
    st.hal.inject(1880)
    run(st, clock, 0.1)
    run(st, clock, cfg.dispense.flow_end_s + cfg.dispense.settle_s + 1)
    assert st.state == State.CAL_ADJUST
    st.on_button("plus"); st.on_button("ok")
    assert store.get("calibration_history")[-1]["by"] == "Петър"
    # ако в централата я върнат на „МПС“, отново е обикновена карта
    store.apply_cards({"rev": 3, "full": False, "remove": [], "upsert": [
        {"card": "0001000077", "registration": "CB0000AA", "company": "ТГ"}]})
    assert store.find_card("0001000077")["kind"] == "vehicle"


def test_old_database_gets_kind_column(tmp_path):
    import sqlite3
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE cards (card TEXT PRIMARY KEY, registration TEXT NOT NULL, company TEXT NOT NULL DEFAULT '')")
    c.execute("INSERT INTO cards VALUES ('0001193046','CB2652CO','ТГ')"); c.commit(); c.close()
    s = Store(str(p))
    assert s.find_card("0001193046") == {"card": "0001193046", "registration": "CB2652CO", "company": "ТГ",
                                         "kind": "vehicle", "name": ""}
