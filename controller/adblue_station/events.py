"""Дневник на събитията: спрян ток, рестарт, четец, дисплей, разходомер, интернет, захранване, часовник.

Събитията се пазят в локалната база и се изпращат при следващата синхронизация; без връзка чакат. Централата ги
приема по id (повторно изпращане обновява записа).

Часовникът: след спиране на тока часът може да е назад, докато не се сверят по интернет. Когато часът „скочи“,
събитията от това пускане се преместват със същата разлика и се изпращат отново.
"""
import logging
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("events")
ALIVE_EVERY_S = 60
CLOCK_JUMP_S = 5


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def read_boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


class EventLog:
    def __init__(self, store, wall=utcnow, clock=time.monotonic, boot_id: str | None = None):
        self.store, self.wall, self.clock = store, wall, clock
        self.boot_id = read_boot_id() if boot_id is None else boot_id
        self.run_id = str(uuid.uuid4())
        self._offset = self._wall_offset()
        self._closed = False

    def add(self, kind: str, level: str = "info", **data) -> None:
        """Никога не хвърля грешка – дневникът не бива да спира колонката."""
        try:
            self.store.add_event(str(uuid.uuid4()), self.run_id, self.wall().isoformat(timespec="seconds"),
                                 kind, level, data)
        except Exception:  # noqa: BLE001
            log.exception("неуспешен запис на събитие %s", kind)

    # ------------------------------------------------------------ пускане / спиране
    def started(self) -> None:
        """Сравнява с последния знак на живот: спрян ток, нормален рестарт или срив на програмата."""
        prev = self.store.get("alive")
        if not prev:
            self.add("start")
        else:
            same_boot = prev.get("boot_id") == self.boot_id
            clean = bool(prev.get("clean"))
            kind, level = {(False, False): ("power_loss", "error"), (False, True): ("reboot", "info"),
                           (True, False): ("program_crash", "error"), (True, True): ("program_restart", "info"),
                           }[(same_boot, clean)]
            self.add(kind, level, last_alive=prev.get("at"))
            if kind == "power_loss":
                self.store.put("last_power_loss", prev.get("at"))
        self.alive()

    def alive(self, clean: bool = False) -> None:
        if self._closed:
            return  # вече е отбелязано нормално спиране – нишката на монитора не бива да го презапише
        self._closed = clean
        try:
            self.store.put("alive", {"at": self.wall().isoformat(timespec="seconds"), "boot_id": self.boot_id,
                                     "clean": clean})
        except Exception:  # noqa: BLE001
            log.exception("неуспешен запис на знак на живот")

    # ------------------------------------------------------------ часовник
    def _wall_offset(self) -> float:
        return self.wall().timestamp() - self.clock()

    def check_clock(self) -> None:
        delta = self._wall_offset() - self._offset
        if abs(delta) < CLOCK_JUMP_S:
            return  # бавното сверяване се натрупва и се хваща, щом надхвърли прага
        self._offset += delta
        self.store.shift_events(self.run_id, delta)
        self.add("clock_fixed", "warn" if abs(delta) >= 60 else "info", seconds=round(delta))


class Watch:
    """Следи едно условие. Събитие се записва само при трайна промяна, за да няма шум от кратки прекъсвания."""

    def __init__(self, ev: EventLog, lost: str, ok: str, after_s: float, level: str = "error"):
        self.ev, self.lost, self.ok, self.after_s, self.level = ev, lost, ok, after_s, level
        self.bad_since: float | None = None
        self.reported = False

    def update(self, good: bool, now: float, **data) -> None:
        if good:
            if self.reported:
                self.ev.add(self.ok, "info", seconds=round(now - self.bad_since))
            self.bad_since, self.reported = None, False
            return
        if self.bad_since is None:
            self.bad_since = now
        if not self.reported and now - self.bad_since >= self.after_s:
            self.reported = True
            self.ev.add(self.lost, self.level, **data)


def default_ifaces(text: str) -> dict[str, int]:
    """/proc/net/route -> {интерфейс: метрика} само за маршрутите към интернет."""
    out: dict[str, int] = {}
    for line in text.splitlines()[1:]:
        p = line.split()
        if len(p) > 7 and p[1] == "00000000" and p[7] == "00000000" and int(p[3], 16) & 1:
            out[p[0]] = min(int(p[6]), out.get(p[0], 1 << 31))
    return out


class Monitor:
    """Проверява устройствата и връзките на 5 s (в собствена нишка)."""

    def __init__(self, ev: EventLog, reader=None, display_last=None, cloud_last=None, db_path: str = "/",
                 routes=None, throttled=None, temp=None, free_mb=None, clock=time.monotonic):
        self.ev, self.reader, self.display_last, self.cloud_last, self.clock = ev, reader, display_last, cloud_last, clock
        self.routes = routes or (lambda: default_ifaces(Path("/proc/net/route").read_text()))
        self.throttled = throttled or self._throttled
        self.temp = temp or (lambda: int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000)
        self.free_mb = free_mb or (lambda: shutil.disk_usage(Path(db_path).parent).free / 1e6)
        self.t0 = clock()
        self.w_reader = Watch(ev, "rfid_lost", "rfid_ok", 15)
        self.w_display = Watch(ev, "display_lost", "display_ok", 60)
        self.w_cloud = Watch(ev, "cloud_lost", "cloud_ok", 0)
        self.w_net = Watch(ev, "net_lost", "net_ok", 60)
        self.w_sim = Watch(ev, "sim_lost", "sim_ok", 180, "warn")
        self.w_power = Watch(ev, "undervoltage", "undervoltage_ok", 0)
        self.w_temp = Watch(ev, "hot", "hot_ok", 60, "warn")
        self.w_disk = Watch(ev, "disk_low", "disk_ok", 0, "warn")
        self.iface: str | None = None
        self._cand: tuple[str, float] | None = None
        self._slow_t = self._alive_t = -1e9
        self._uv_seen = False
        self._power: dict = {}
        self._sim_seen = False

    @staticmethod
    def _throttled() -> int:
        r = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=10)
        return int(r.stdout.strip().split("=")[1], 16)

    def _network(self, now: float) -> None:
        r = self.routes()
        self.w_net.update(bool(r), now)
        self._sim_seen = self._sim_seen or any(i.startswith("wwan") for i in r)
        if self._sim_seen:
            self.w_sim.update(any(i.startswith("wwan") for i in r), now)
        cur = min(r, key=r.get) if r else None
        if cur is None or cur == self.iface:
            self._cand = None
        elif self._cand is None or self._cand[0] != cur:
            self._cand = (cur, now)
        elif now - self._cand[1] >= 30:
            if self.iface is not None:
                self.ev.add("net_switch", "warn" if cur.startswith("wwan") else "info", old=self.iface, new=cur)
            self.iface, self._cand = cur, None

    def _slow(self, now: float) -> None:
        t = self.throttled()
        if t & 0x10000 and not t & 1 and not self._uv_seen:
            self.ev.add("undervoltage_seen", "warn")  # било е между две проверки
        self._uv_seen = self._uv_seen or bool(t & 0x10001)
        self.w_power.update(not t & 1, now)
        self._power = {"low_now": bool(t & 1), "low_seen": bool(t & 0x10001)}

    def step(self) -> None:
        now = self.clock()
        checks = [self.ev.check_clock, lambda: self._network(now)]
        if self.reader is not None:
            checks.append(lambda: self.w_reader.update(bool(self.reader.connected), now))
        if self.display_last is not None:
            last = self.display_last()
            checks.append(lambda: self.w_display.update(last is not None and now - last < 10, now))
        if self.cloud_last is not None:
            last_c, limit = self.cloud_last()
            checks.append(lambda: self.w_cloud.update(now - (self.t0 if last_c is None else last_c) < limit, now))
        if now - self._alive_t >= ALIVE_EVERY_S:
            self._alive_t = now
            checks.append(self.ev.alive)
        if now - self._slow_t >= 60:
            self._slow_t = now
            checks += [lambda: self._slow(now), lambda: self._temp(now), lambda: self._disk(now)]
        for c in checks:  # грешка в една проверка не спира другите
            try:
                c()
            except Exception as e:  # noqa: BLE001
                log.debug("проверка: %s", e)

    def power_status(self) -> dict:
        """Захранване на контролера за уеб → Колонки (само чете, без външни команди)."""
        out = {**self._power, "last_loss": self.ev.store.get("last_power_loss")}
        try:
            out["uptime_s"] = round(float(Path("/proc/uptime").read_text().split()[0]))
        except (OSError, ValueError):
            pass
        return out

    def _temp(self, now: float) -> None:
        t = self.temp()
        self.w_temp.update(t < (75 if self.w_temp.reported else 80), now, celsius=round(t))

    def _disk(self, now: float) -> None:
        mb = self.free_mb()
        self.w_disk.update(mb >= 500, now, free_mb=round(mb))

    def loop(self, stop: threading.Event) -> None:
        while not stop.wait(5):
            self.step()
