"""Логика на колонката (машина на състоянията).

  IDLE --карта OK--> AUTHORIZED (помпа ВКЛ) --импулси--> DISPENSING --край/STOP/лимит--> STOPPING (помпа ИЗКЛ)
       --след settle_s--> запис в опашката --> IDLE

Правила за безопасност:
* При стартиране помпата е ИЗКЛЮЧЕНА; прекъсната сесия НЕ се възобновява, а се записва като "interrupted".
* Сесията се записва на диска ПРЕДИ помпата да се включи.
* STOP, лимитите и грешките имат предимство; отпускане на STOP не стартира нищо.
* Помпата: максимум 20 мин работа, после поне 20 мин почивка (пази се и след рестарт).
* Изпуснати импулси (претоварване) -> зареждането спира и се маркира ("pulse_loss").
"""
import logging
import math
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum

from . import VERSION
from .normalize import normalize_card

log = logging.getLogger("station")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class State(str, Enum):
    IDLE = "idle"
    AUTHORIZED = "authorized"
    DISPENSING = "dispensing"
    STOPPING = "stopping"
    CAL_ADJUST = "cal_adjust"  # калибрация: нагласяне на реалния обем с + / −


@dataclass
class Session:
    id: str
    card: str
    registration: str
    company: str
    started_at: str
    t0: float
    k: float = 94.0              # импулса/литър, валидни в началото на сесията
    calibration: bool = False    # сесия за калибрация (налива се в еталонен съд)
    pulses: int = 0
    check_pulses: int = 0
    lost: int = 0
    last_pulse_t: float | None = None
    first_pulse_t: float | None = None   # за средния дебит: от първия до последния импулс
    stop_reason: str = ""
    stop_t: float | None = None
    win_t: float | None = None   # прозорец за проверка на дебита
    win_p: int = 0


class DutyTracker:
    """20/20 ограничение на помпата. Пази състоянието в базата, за да важи и след рестарт."""

    def __init__(self, cfg, store, clock, wall):
        self.cfg, self.store, self.clock, self.wall = cfg, store, clock, wall
        now = clock()
        self.on_since: float | None = None
        self.accum = 0.0
        self.off_since = now - cfg.min_off_s  # по подразбиране: помпата е почивала достатъчно
        self.lockout_until = 0.0
        st = store.get("duty")
        if not st:
            return
        if st.get("pump_on"):
            # Токът е спрял докато помпата работи – не знаем колко е работила: пълна почивка.
            log.warning("рестарт по време на работа на помпата – задължителна почивка %d s", cfg.min_off_s)
            self.accum = cfg.max_on_s
            self.off_since = now
            self.lockout_until = now + cfg.min_off_s
            self._save(False)
            return
        off_age = max(0.0, wall().timestamp() - st.get("last_off_wall", 0))
        if off_age < cfg.min_off_s:
            self.accum = float(st.get("accum", 0.0))
            self.off_since = now - off_age
            if self.accum >= cfg.max_on_s:
                self.lockout_until = now + (cfg.min_off_s - off_age)

    def _save(self, pump_on: bool):
        self.store.put("duty", {"pump_on": pump_on, "accum": self.accum, "last_off_wall": self.wall().timestamp()})

    def locked_for(self, now: float) -> float:
        return max(0.0, self.lockout_until - now)

    def turned_on(self, now: float):
        if now - self.off_since >= self.cfg.min_off_s:
            self.accum = 0.0  # почивала е достатъчно – нов цикъл
        self.on_since = now
        self._save(True)

    def turned_off(self, now: float):
        if self.on_since is not None:
            self.accum += now - self.on_since
        self.on_since = None
        self.off_since = now
        if self.accum >= self.cfg.max_on_s:
            self.lockout_until = now + self.cfg.min_off_s
        self._save(False)

    def on_time(self, now: float) -> float:
        return self.accum + (now - self.on_since if self.on_since is not None else 0.0)

    def work_left(self, now: float) -> float:
        """Колко още може да работи помпата до задължителната почивка (за обратния брояч)."""
        if self.locked_for(now) > 0:
            return 0.0
        if self.on_since is None and now - self.off_since >= self.cfg.min_off_s:
            return float(self.cfg.max_on_s)  # почивала е достатъчно – следващото пускане е нов цикъл
        return max(0.0, self.cfg.max_on_s - self.on_time(now))

    def exceeded(self, now: float) -> bool:
        return self.on_since is not None and self.on_time(now) >= self.cfg.max_on_s


class Station:
    def __init__(self, cfg, hal, store, display, clock=time.monotonic, wall=utcnow, event=None):
        self.event = event or (lambda kind, level="info", **data: None)  # дневник на събитията (events.py)
        self.no_flow_streak = 0      # поредни приети карти без нито един импулс
        self._unc_new = 0            # импулси без разрешение, още незаписани в дневника
        self._unc_t = -1e9
        self.cfg, self.hal, self.store, self.display = cfg, hal, store, display
        self.clock, self.wall = clock, wall
        self.hal.set_pump(False)  # ПЪРВО: помпата изключена
        self.state = State.IDLE
        self.s: Session | None = None
        self.uncommanded_pulses = 0
        self.pulses_total = 0        # от пускането на програмата, с и без разрешение
        self.started_at = self._now_iso()
        self.io = {"pulse_at": None, "pump_on_at": None, "pump_off_at": None, **store.get("io", {})}
        self.recent_rejects: deque = deque(maxlen=20)
        self._last_persist = 0.0
        self._msg_until = 0.0
        self.msg_code: str | None = None
        self.last_liters = 0.0
        self.cal: dict | None = None  # данни при нагласяне на калибрацията
        self.cal_cards: dict[str, str] = {}  # номер -> име (кой калибрира)
        for c in cfg.calibration.cards:
            number, name = (c.get("card"), c.get("name", "")) if isinstance(c, dict) else (c, "")
            try:
                self.cal_cards[normalize_card(number)] = name or "Калибровка"
            except ValueError:
                log.error("невалидна калибровъчна карта в настройките: %r", c)
        self.duty = DutyTracker(cfg.duty, store, clock, wall)
        self._recover()
        self._idle_screen()

    def _now_iso(self) -> str:
        return self.wall().isoformat(timespec="seconds")

    # ------------------------------------------------------------ калибрация (импулса/литър)
    @property
    def k(self) -> float:
        """Текущият коефициент: последната запазена калибрация или стойността от настройките."""
        return float(self.store.get("calibration", {}).get("pulses_per_liter", self.cfg.dispense.pulses_per_liter))

    @property
    def calibration_id(self) -> str:
        return self.store.get("calibration", {}).get("id", self.cfg.dispense.calibration_id)

    # ------------------------------------------------------------ помощни
    @property
    def has_check_channel(self) -> bool:
        return self.cfg.gpio.flow_check_pin is not None

    def liters(self, pulses: int) -> float:
        return pulses / (self.s.k if self.s is not None else self.k)

    def _persist(self):
        self.store.save_session(asdict(self.s))

    def _idle_screen(self):
        self.display.show("AdBlue", "Поднесете карта")

    def _message(self, l1: str, l2: str = "", secs: float = 6.0, code: str | None = None):
        self.display.show(l1, l2)
        self._msg_until = self.clock() + secs
        self.msg_code = code  # за дисплея (Modbus HR6); изчиства се, когато съобщението изтече

    def _reject(self, card: str, reason: str):
        self.recent_rejects.append({"at": self.wall().isoformat(timespec="seconds"), "card": card, "reason": reason})
        log.info("отказ: карта %s (%s)", card, reason)
        self.event("card_rejected", "info", card=card, reason=reason)

    def _tx(self, s: dict, status: str, stop_reason: str, extra_flags=(), ended_at: str | None = None) -> dict:
        k = float(s.get("k") or self.k)
        pulses = int(s["pulses"])
        flags = list(extra_flags)
        if s.get("calibration"):
            flags.append("calibration")  # налято в еталонен съд, не в МПС
        if stop_reason == "implausible_flow":
            flags.append("implausible_flow")  # количеството е съмнително – за проверка
        if s.get("lost"):
            flags.append("pulse_loss")
        if self.has_check_channel and abs(s.get("check_pulses", 0) - pulses) > max(3, 0.02 * pulses):
            flags.append("meter_channel_mismatch")  # двата канала на разходомера не съвпадат
        return {
            "id": s["id"], "card": s["card"], "registration": s["registration"],
            "started_at": s["started_at"], "ended_at": ended_at,
            "liters": round(pulses / k, 3), "pulses": pulses, "pulses_per_liter": k,
            "calibration_id": self.calibration_id,
            "stop_reason": stop_reason, "flags": flags, "status": status,
            "flow_s": self._flow_s(s),
        }

    @staticmethod
    def _flow_s(s: dict) -> float | None:
        """Секунди реален поток. Импулсите идват на порции (на всеки tick), затова се добавя една порция отгоре."""
        a, b = s.get("first_pulse_t"), s.get("last_pulse_t")
        if a is None or b is None or b < a:
            return None
        return round(b - a + 0.1, 1)

    def _recover(self):
        for d in self.store.open_sessions():
            tx = self._tx(d, "interrupted", "power_loss", ["power_loss"])
            self.store.close_session(d["id"], tx)
            log.warning("прекъснато зареждане при рестарт: %s %s %.3f L – записано като interrupted",
                        d["registration"], d["card"], tx["liters"])
            self.event("fill_interrupted", "error", registration=d["registration"], card=d["card"], liters=tx["liters"])

    # ------------------------------------------------------------ събития
    def on_card(self, raw: str):
        now = self.clock()
        try:
            card = normalize_card(raw)
        except ValueError:
            self._message("Нечетима карта", "Опитайте пак", code="unreadable")
            return
        if self.state in (State.AUTHORIZED, State.DISPENSING):
            if self.s and card == self.s.card:
                self._stop("card_again", now)  # същата карта отново = край
            else:
                self._message("Колонката е заета", "", code="busy")
            return
        if self.state in (State.STOPPING, State.CAL_ADJUST):
            return
        info = self.store.find_card(card)
        # калибровъчна: от настройките на колонката или отбелязана в централата (вид „калибровъчна“)
        calibration = card in self.cal_cards or bool(info and info.get("kind") == "calibration")
        if calibration:
            name = self.cal_cards.get(card) or (info or {}).get("name") or (info or {}).get("registration") or "Калибровка"
            info = {"registration": "CALIBRATION", "company": name}
        if info is None:
            self._reject(card, "unknown_or_blocked")
            self._message("Непозната карта", card, code="unknown_card")
            return
        wait = self.duty.locked_for(now)
        if wait > 0:
            self._reject(card, "pump_rest")
            self._message("Помпата почива", f"още {math.ceil(wait / 60)} мин", code="pump_rest")
            return
        if self.hal.read_stop():
            self._message("Отпуснете STOP", "", code="release_stop")
            return

        self.s = Session(id=str(uuid.uuid4()), card=card, registration=info["registration"],
                         company=info["company"], started_at=self.wall().isoformat(), t0=now,
                         k=self.k, calibration=calibration)
        self._persist()  # на диска ПРЕДИ включване
        self.hal.set_pump(True)
        self.duty.turned_on(now)
        self.state = State.AUTHORIZED
        self.io["pump_on_at"] = self._now_iso()
        self._msg_until = 0
        log.info("разрешено: %s %s (%s)", card, info["registration"], info["company"])

    def on_stop(self):
        if self.state in (State.AUTHORIZED, State.DISPENSING):
            self._stop("stop_button", self.clock())

    def _stop(self, reason: str, now: float):
        self.hal.set_pump(False)  # първо изключване, после всичко останало
        self.duty.turned_off(now)
        self.s.stop_reason = reason
        self.s.stop_t = now
        self.state = State.STOPPING
        self._persist()
        self.io["pump_off_at"] = self._now_iso()
        self.store.put("io", self.io)
        log.info("спиране: %s, %.3f L", reason, self.liters(self.s.pulses))

    def _finalize(self):
        s = self.s
        status = ("calibration" if s.calibration else "completed") if s.pulses > 0 else "no_flow"
        tx = self._tx(asdict(s), status, s.stop_reason, ended_at=self.wall().isoformat())
        self.store.close_session(s.id, tx)
        self.s = None
        log.info("зареждане: %s %s %.3f L (%s)", tx["card"], tx["registration"], tx["liters"], s.stop_reason)
        self._fill_events(s, tx)
        if s.calibration and s.pulses > 0:
            measured = round(s.pulses / s.k, 2)
            self.cal = {"pulses": s.pulses, "k_old": s.k, "measured": measured, "target": measured,
                        "t": self.clock(), "tx_id": s.id, "card": s.card, "by": s.company}
            self.state = State.CAL_ADJUST
            log.info("калибрация: %d импулса = %.2f L при k=%.3f – нагласете реалния обем", s.pulses, measured, s.k)
            return
        self.state = State.IDLE
        self.last_liters = tx["liters"]
        self._message(tx["registration"], f"{tx['liters']:.2f} L", secs=15, code="fill_done" if s.pulses > 0 else "no_flow")

    def _fill_events(self, s: Session, tx: dict):
        who = {"registration": tx["registration"], "card": tx["card"], "liters": tx["liters"]}
        if s.pulses == 0 and s.stop_reason == "no_flow_timeout":
            self.no_flow_streak += 1
            # един случай = може просто да не е налято; три поредни = вероятно разходомер, кабел или помпа
            if self.no_flow_streak >= 3:
                self.event("flow_sensor_suspect", "error", count=self.no_flow_streak, **who)
            else:
                self.event("no_flow", "error", **who)
        elif s.pulses:
            self.no_flow_streak = 0
        if s.stop_reason in ("implausible_flow", "pulse_loss"):
            self.event(s.stop_reason, "error", **who)
        elif s.stop_reason in ("max_liters", "max_time", "pump_duty_limit"):
            self.event(s.stop_reason, "warn", **who)
        if "meter_channel_mismatch" in tx["flags"]:
            self.event("meter_channel_mismatch", "error", pulses=s.pulses, check_pulses=s.check_pulses, **who)

    # ------------------------------------------------------------ бутони от дисплея
    def on_button(self, name: str):
        """Бутони на сензорния дисплей: stop | plus | minus | plus_big | minus_big | ok | cancel."""
        if name == "stop":
            self.on_stop()
            return
        if self.state != State.CAL_ADJUST or self.cal is None:
            return
        c = self.cal
        c["t"] = self.clock()
        step = {"plus": self.cfg.calibration.step_l, "minus": -self.cfg.calibration.step_l,
                "plus_big": self.cfg.calibration.big_step_l, "minus_big": -self.cfg.calibration.big_step_l}
        if name in step:
            c["target"] = round(max(0.01, c["target"] + step[name]), 2)
        elif name == "ok":
            self._apply_calibration()
        elif name == "cancel":
            log.info("калибрация отказана – коефициентът остава %.3f", c["k_old"])
            self._end_calibration("Калибрация", "отказана, без промяна")

    def _apply_calibration(self):
        c = self.cal
        k_new = c["pulses"] / c["target"]
        change = abs(k_new - c["k_old"]) / c["k_old"] * 100
        if change > self.cfg.calibration.max_change_pct:
            log.warning("калибрация отказана: промяна %.1f%% > %.0f%%", change, self.cfg.calibration.max_change_pct)
            self._message("Твърде голяма корекция", f"{change:.0f}% – проверете съда", secs=4, code="cal_too_big")
            return
        now_wall = self.wall()
        rec = {"pulses_per_liter": round(k_new, 4), "id": f"cal-{now_wall:%Y%m%d-%H%M}",
               "at": now_wall.isoformat(timespec="seconds"), "previous": c["k_old"], "pulses": c["pulses"],
               "measured_l": c["measured"], "reference_l": c["target"], "tx_id": c["tx_id"],
               "card": c["card"], "by": c["by"]}
        self.store.put("calibration", rec)
        hist = self.store.get("calibration_history", [])
        self.store.put("calibration_history", (hist + [rec])[-50:])
        log.warning("НОВА КАЛИБРАЦИЯ %s от „%s“: %.4f -> %.4f имп/L (%d имп, отчетено %.2f L, реално %.2f L)",
                    rec["id"], c["by"], c["k_old"], k_new, c["pulses"], c["measured"], c["target"])
        self.event("calibration_saved", "info", by=c["by"], old=round(c["k_old"], 4), new=round(k_new, 4))
        self._end_calibration("Калибрирано ✓", f"{k_new:.2f} имп/L", code="cal_saved")

    def _end_calibration(self, l1: str, l2: str, code: str = "cal_cancelled"):
        self.cal = None
        self.state = State.IDLE
        self._message(l1, l2, secs=8, code=code)

    # ------------------------------------------------------------ цикъл (~20 пъти/сек)
    def tick(self):
        now = self.clock()
        main, check, lost = self.hal.take_pulses()
        if main:
            self.pulses_total += main
            self.io["pulse_at"] = self._now_iso()
        if self.s is not None:
            self.s.pulses += main
            self.s.check_pulses += check
            self.s.lost += lost
            if main:
                if self.s.first_pulse_t is None:
                    self.s.first_pulse_t = now
                self.s.last_pulse_t = now
        elif main:
            self.uncommanded_pulses += main
            self._unc_new += main
            log.warning("поток БЕЗ разрешение: %d импулса", main)
        if self._unc_new and now - self._unc_t >= 600:  # най-много един запис на 10 мин
            self.event("uncommanded_flow", "warn", pulses=self._unc_new)
            self._unc_new, self._unc_t = 0, now

        if self.hal.read_stop():
            self.on_stop()

        d = self.cfg.dispense
        if self.state == State.AUTHORIZED:
            if lost:
                self._stop("pulse_loss", now)
            elif self.s.pulses > 0:
                self.state = State.DISPENSING
            elif now - self.s.t0 >= d.auth_timeout_s:
                self._stop("no_flow_timeout", now)
        if self.state == State.DISPENSING:
            if self.s.win_t is None:
                self.s.win_t, self.s.win_p = now, 0
            self.s.win_p += main
            implausible = False
            if now - self.s.win_t >= d.flow_check_window_s:
                lpm = self.liters(self.s.win_p) / (now - self.s.win_t) * 60
                implausible = lpm > d.max_flow_lpm
                if implausible:
                    log.error("нереален дебит %.0f L/min – смущения по разходомера", lpm)
                self.s.win_t, self.s.win_p = now, 0
            if implausible:
                self._stop("implausible_flow", now)
            elif self.s.lost:
                self._stop("pulse_loss", now)
            elif self.liters(self.s.pulses) >= (self.cfg.calibration.max_liters if self.s.calibration else d.max_liters):
                self._stop("max_liters", now)
            elif now - self.s.last_pulse_t >= d.flow_end_s:
                self._stop("flow_ended", now)
        if self.state in (State.AUTHORIZED, State.DISPENSING) and self.duty.exceeded(now):
            self._stop("pump_duty_limit", now)
        if self.state in (State.AUTHORIZED, State.DISPENSING) and now - self.s.t0 >= d.max_duration_s:
            self._stop("max_time", now)
        if self.state == State.STOPPING and now - self.s.stop_t >= d.settle_s:
            self._finalize()
        if self.state == State.CAL_ADJUST and now - self.cal["t"] >= self.cfg.calibration.adjust_timeout_s:
            log.info("калибрация: изтекло време без действие – без промяна")
            self._end_calibration("Калибрация", "изтече времето, без промяна")

        if self.s is not None and now - self._last_persist >= 1.0:
            self._persist()
            self._last_persist = now
        self._screen(now)

    def _screen(self, now: float):
        if self.state == State.CAL_ADJUST:
            if now >= self._msg_until:
                c = self.cal
                self.display.show("КАЛИБРАЦИЯ  + / −", f"Отчетено {c['measured']:.2f} L  Реално {c['target']:.2f} L")
        elif self.state == State.AUTHORIZED:
            left = max(0, int(self.cfg.dispense.auth_timeout_s - (now - self.s.t0)))
            title = f"КАЛИБРАЦИЯ ({self.s.company}) – наливайте в съда" if self.s.calibration else self.s.registration
            self.display.show(title, f"Наливайте ({left} s)")
        elif self.state in (State.DISPENSING, State.STOPPING):
            title = "КАЛИБРАЦИЯ" if self.s.calibration else self.s.registration
            self.display.show(title, f"{self.liters(self.s.pulses):.2f} L")
        elif now >= self._msg_until:
            # докато помпата почива – съобщението стои на дисплея с обратния брояч
            self.msg_code = "pump_rest" if self.duty.locked_for(now) > 0 else None
            self._idle_screen()

    # ------------------------------------------------------------ състояние за централата
    def io_status(self) -> dict:
        """Импулси и релета за уеб → Колонки. Вика се от нишката на синхронизацията: само чете."""
        out = {**self.io, "pulses": self.pulses_total, "since": self.started_at, "no_flow_streak": self.no_flow_streak,
               "pump_expected": self.state in (State.AUTHORIZED, State.DISPENSING)}
        try:
            out["relays"] = self.hal.relays()
            out["flow_open"] = self.hal.flow_level()
        except Exception:  # noqa: BLE001 – статусът не бива да спира синхронизацията
            log.exception("неуспешно четене на входовете/изходите")
        return out

    def status(self) -> dict:
        now = self.clock()
        return {
            "sw": VERSION, "state": self.state.value, "cards": self.store.card_count(),
            "outbox": self.store.pending_count(), "uncommanded_pulses": self.uncommanded_pulses,
            "pump_on_time_s": round(self.duty.on_time(now)), "pump_rest_s": round(self.duty.locked_for(now)),
            "pump_work_left_s": round(self.duty.work_left(now)),
            "duty_max_on_s": round(self.cfg.duty.max_on_s), "duty_min_off_s": round(self.cfg.duty.min_off_s),
            "recent_rejects": list(self.recent_rejects)[-5:],
            "pulses_per_liter": round(self.k, 4), "calibration_id": self.calibration_id,
            "io": self.io_status(),
        }

    def hmi(self) -> dict:
        """Данни за сензорния дисплей (Modbus регистрите се пълнят оттук)."""
        s, c = self.s, self.cal
        now = self.clock()
        flow_left = 0
        if s is not None and self.state == State.AUTHORIZED:
            flow_left = max(0, int(self.cfg.dispense.auth_timeout_s - (now - s.t0)))
        elif s is not None and self.state == State.DISPENSING and s.last_pulse_t is not None:
            flow_left = max(0, int(self.cfg.dispense.flow_end_s - (now - s.last_pulse_t)))
        return {
            "state": self.state.value,
            "msg": self.msg_code, "last_liters": self.last_liters,
            "pump_rest_min": math.ceil(self.duty.locked_for(now) / 60), "flow_timeout_s": flow_left,
            "pump_rest_s": math.ceil(self.duty.locked_for(now)), "pump_work_left_s": math.ceil(self.duty.work_left(now)),
            "registration": s.registration if s else "",
            "liters": round(self.liters(s.pulses), 2) if s else 0.0,
            "calibration": bool(s and s.calibration) or c is not None,
            "cal_measured": c["measured"] if c else 0.0,
            "cal_target": c["target"] if c else 0.0,
            "pulses_per_liter": round(self.k, 4),
            "message": list(self.display.lines) if hasattr(self.display, "lines") else [],
        }
