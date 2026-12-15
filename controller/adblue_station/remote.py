"""Отдалечен достъп при нужда (Tailscale).

Централата казва до кога е разрешен (remote_until, UTC). Колонката:
* отваря достъпа само когато никой не зарежда;
* го затваря сама при изтичане – дори без връзка с централата (собствен часовник, проверка на 15 s);
* никога не го държи отворен повече от MAX_OPEN от момента на последното разрешение;
* при старт на програмата винаги го затваря (безопасно състояние по подразбиране).

Самото отваряне/затваряне е в root скрипта /usr/local/sbin/adblue-remote (on | off | status), пуснат през sudo
само с тези аргументи (sudoers). Ако remote_cmd е празен – функцията е изключена.
"""
import json
import logging
import subprocess
import threading
from datetime import datetime, timedelta, timezone

log = logging.getLogger("remote")
MAX_OPEN = timedelta(hours=4)


class RemoteAccess:
    def __init__(self, cmd, busy_fn, now_fn=None, run=None):
        self.cmd = list(cmd or [])
        self.busy_fn = busy_fn
        self.now = now_fn or (lambda: datetime.now(timezone.utc))
        self.run = run or self._run
        self.until: datetime | None = None
        self.active = False
        self.error = ""
        self.ssh_sessions = 0
        self.ssh_from: list = []
        self._lock = threading.RLock()

    @property
    def enabled(self) -> bool:
        return bool(self.cmd)

    def _run(self, action: str) -> str:
        r = subprocess.run(self.cmd + [action], capture_output=True, text=True, timeout=90)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout).strip()[-200:] or f"код {r.returncode}")
        return r.stdout

    def _set_error(self, msg: str):
        if msg != self.error:
            (log.error if msg else log.info)("отдалечен достъп: %s", msg or "грешката отмина")
        self.error = msg

    def close_on_start(self):
        if not self.enabled:
            return
        try:
            self.run("off")
        except Exception as e:  # noqa: BLE001
            self._set_error(f"затваряне при старт: {e}")

    def set_until(self, iso: str | None):
        """Отговорът от централата. None = затворено."""
        until = None
        if iso:
            try:
                until = datetime.fromisoformat(iso)
                if until.tzinfo is None:
                    until = until.replace(tzinfo=timezone.utc)
                until = min(until, self.now() + MAX_OPEN)
            except ValueError:
                log.error("невалиден remote_until от централата: %r", iso)
                until = None
        with self._lock:
            self.until = until
        self.tick()

    def tick(self):
        if not self.enabled:
            return
        with self._lock:
            want = self.until is not None and self.now() < self.until
            try:
                if want and not self.active:
                    if self.busy_fn():
                        self._set_error("чака края на зареждането")
                        return
                    self.run("on")
                    self.active = True
                    self._set_error("")
                    log.warning("ОТДАЛЕЧЕН ДОСТЪП ОТВОРЕН до %s", self.until.isoformat(timespec="minutes"))
                elif not want and self.active:
                    self.run("off")
                    self.active, self.ssh_sessions, self.ssh_from = False, 0, []
                    self.until = None
                    self._set_error("")
                    log.warning("отдалеченият достъп е затворен")
                if self.active:
                    st = json.loads(self.run("status") or "{}")
                    self.ssh_sessions = int(st.get("ssh_sessions", 0))
                    self.ssh_from = list(st.get("ssh_from", []))[:5]
            except Exception as e:  # noqa: BLE001 – опитва пак при следващата проверка
                self._set_error(str(e)[:200])

    def status(self) -> dict:
        if not self.enabled:
            return {"available": False}
        with self._lock:
            return {"available": True, "active": self.active,
                    "until": self.until.isoformat() if self.until else None,
                    "ssh_sessions": self.ssh_sessions, "ssh_from": self.ssh_from, "error": self.error}

    def loop(self, stop: threading.Event, every_s: float = 15):
        while not stop.wait(every_s):
            self.tick()
