"""Стартиране:  python -m adblue_station --config /etc/adblue/config.json [--sim]

--sim: без хардуер. Команди от клавиатурата:
   card 0001193046     поднасяне на карта
   flow 40 [34]        наливане на 40 L (с 34 L/min)
   stop                натискане на STOP
   + [n] / - [n]       калибрация: +/− 0.01 L (n пъти);  ++ / --  +/− 0.1 L
   ok / cancel         калибрация: запази / откажи
   status              състояние
"""
import argparse
import json
import logging
import queue
import signal
import sys
import threading
import time
from pathlib import Path

from . import VERSION
from .config import load
from .display import LogDisplay
from .hal import GpiodHal, MockHal
from .station import State, Station
from .store import Store
from .events import EventLog, Monitor
from .backup import DataBackup
from .net import NetAdmin, run_json
from .remote import RemoteAccess
from .sync import SyncClient

log = logging.getLogger("main")


def sim_console(hal: MockHal, cfg, cards: queue.Queue, buttons: queue.Queue, station: Station, stop: threading.Event):
    def pour(liters: float, lpm: float):
        k = cfg.dispense.pulses_per_liter
        total, step = round(liters * k), 0.1
        per = lpm / 60 * k * step
        done, acc = 0, 0.0
        while done < total and not stop.is_set():
            acc += per
            n = min(int(acc), total - done)
            acc -= n
            hal.inject(n)
            done += n
            time.sleep(step)

    for line in sys.stdin:
        p = line.split()
        if not p:
            continue
        if p[0] == "card" and len(p) > 1:
            cards.put(p[1])
        elif p[0] == "flow" and len(p) > 1:
            threading.Thread(target=pour, args=(float(p[1]), float(p[2]) if len(p) > 2 else 34.0), daemon=True).start()
        elif p[0] == "stop":
            hal.stop_pressed = True
            time.sleep(0.3)
            hal.stop_pressed = False
        elif p[0] == "status":
            print(station.status(), station.hmi(), flush=True)
        elif p[0] in ("+", "-", "++", "--", "ok", "cancel"):
            btn = {"+": "plus", "-": "minus", "++": "plus_big", "--": "minus_big"}.get(p[0], p[0])
            n = int(p[1]) if len(p) > 1 and p[0] in ("+", "-", "++", "--") else 1
            for _ in range(n):
                buttons.put(btn)
        else:
            print(__doc__, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="/etc/adblue/config.json")
    ap.add_argument("--sim", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load(a.config)
    log.info("AdBlue колонка %s, устройство %s", VERSION, cfg.device_id)

    store = Store(cfg.db_path)
    hal = MockHal() if (a.sim or cfg.hal == "mock") else GpiodHal(cfg.gpio)
    events = EventLog(store)
    events.started()
    station = Station(cfg, hal, store, LogDisplay(), event=events.add)
    cards: queue.Queue = queue.Queue()
    buttons: queue.Queue = queue.Queue()  # бутони от дисплея (Modbus) или от симулатора
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())

    reader = display_last = client = monitor = None
    if a.sim:
        threading.Thread(target=sim_console, args=(hal, cfg, cards, buttons, station, stop), daemon=True).start()
    else:
        from .rfid import make_reader
        reader = make_reader(cfg.rfid, cards.put)
        reader.start()
    if cfg.hmi.enabled:
        from .modbus import ModbusRtuSerial, ModbusServer
        try:
            if cfg.hmi.mode == "rtu":
                hmi = ModbusRtuSerial(cfg.hmi.serial_port, cfg.hmi.baud, cfg.hmi.unit_id, station.hmi, buttons.put,
                                      rs485=cfg.hmi.rs485)
                hmi.start()
                display_last = lambda: hmi.core.last_req  # noqa: E731
            else:
                ModbusServer(cfg.hmi.host, cfg.hmi.port, station.hmi, buttons.put).start()
        except OSError as e:  # колонката работи и без дисплея
            log.error("Modbus за дисплея не стартира: %s", e)
    remote = RemoteAccess(cfg.remote_cmd, busy_fn=lambda: bool(store.open_sessions()))
    remote.close_on_start()
    if remote.enabled:
        threading.Thread(target=remote.loop, args=(stop,), name="remote", daemon=True).start()
    backup = DataBackup(store, json.loads(Path(a.config).read_text(encoding="utf-8")),
                        run=(lambda act, data: run_json(cfg.config_cmd, act, data)) if cfg.config_cmd else None,
                        busy_fn=lambda: station.state != State.IDLE or bool(store.open_sessions()))
    net = NetAdmin(cfg.net_cmd, cfg.server_url, handlers={"restore_data": backup.restore})
    if cfg.server_url:
        def on_reply(d):
            net.on_reply(d)
            backup.on_reply(d)
            remote.set_until(d.get("remote_until"))
        client = SyncClient(cfg, store, lambda: {**station.status(), "remote": remote.status(),
                                                 "power": monitor.power_status() if monitor else {},
                                                 "net": net.status()},
                            on_reply=on_reply, results_fn=net.results, extra_fn=backup.payload)
        net.wake = backup.wake = client.wake.set
        if net.enabled:
            threading.Thread(target=net.loop, args=(stop,), name="net", daemon=True).start()
        threading.Thread(target=client.run, args=(stop,), name="sync", daemon=True).start()
    else:
        log.warning("няма server_url – работи само локално")
    if not a.sim:
        monitor = Monitor(events, reader=reader, display_last=display_last,
                          cloud_last=client.cloud_state if client else None, db_path=cfg.db_path)
        threading.Thread(target=monitor.loop, args=(stop,), name="events", daemon=True).start()

    try:
        while not stop.is_set():
            while not cards.empty():
                station.on_card(cards.get_nowait())
            while not buttons.empty():
                station.on_button(buttons.get_nowait())
            station.tick()
            stop.wait(0.05)
        events.alive(clean=True)  # нормално спиране – при следващото пускане не се брои за спрян ток
    except BaseException as e:
        log.exception("критична грешка – помпата се изключва, програмата спира (systemd ще я рестартира)")
        hal.set_pump(False)  # ПЪРВО помпата, после записът
        events.add("program_error", "error", error=f"{type(e).__name__}: {e}"[:300])
        raise
    finally:
        hal.set_pump(False)
        hal.close()
        log.info("спряно, помпата е изключена")


if __name__ == "__main__":
    main()
