"""Мрежи: състояние на 4G и Wi-Fi и команди от уеб → Колонки → Мрежи (търсене, свързване, забравяне).

Централата дава командите в отговора на синхронизацията; резултатът се праща веднага щом е готов и се пази, докато
централата не го потвърди. Самата работа е в root скрипта /usr/local/sbin/adblue-net, пуснат през sudo само с
четирите позволени действия. Ако net_cmd е празен – функцията е изключена.
"""
import json
import logging
import queue
import subprocess
import threading

log = logging.getLogger("net")
ACTIONS = {"wifi_scan": "scan", "wifi_connect": "connect", "wifi_forget": "forget"}
REFRESH_S = 45


def run_json(cmd: list, action: str, data: dict | None = None) -> dict:
    """Пуска root скрипт с една дума за действие, данни на stdin и JSON отговор."""
    r = subprocess.run(cmd + [action], input=json.dumps(data or {}), capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-200:] or f"код {r.returncode}")
    return json.loads(r.stdout)


class NetAdmin:
    def __init__(self, cmd, server_url: str = "", run=None, wake=None, handlers=None):
        self.cmd = list(cmd or [])
        self.check_url = server_url.rstrip("/") + "/healthz"
        self.run = run or self._run
        self.wake = wake or (lambda: None)  # буди синхронизацията, за да замине резултатът веднага
        self.handlers = dict(handlers or {})  # други команди: вид -> функция(данни) -> резултат
        self._q: queue.Queue = queue.Queue()
        self._seen: set[str] = set()
        self._results: dict[str, dict] = {}
        self._status: dict = {}
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.cmd)

    def _run(self, action: str, data: dict | None = None) -> dict:
        return run_json(self.cmd, action, data)

    # ------------------------------------------------------------ от нишката на синхронизацията
    def status(self) -> dict:
        with self._lock:
            return {"available": self.enabled, **self._status}

    def results(self) -> list[dict]:
        with self._lock:
            return list(self._results.values())

    def on_reply(self, d: dict) -> None:
        with self._lock:
            for cid in d.get("commands_done") or []:
                self._results.pop(cid, None)
        if not self.enabled:
            return
        for c in d.get("commands") or []:
            if c.get("id") and c["id"] not in self._seen:
                self._seen.add(c["id"])
                self._q.put(c)

    # ------------------------------------------------------------ собствена нишка
    def refresh(self) -> None:
        try:
            st = self.run("status")
        except Exception as e:  # noqa: BLE001 – ще опита пак
            log.warning("състояние на мрежите: %s", e)
            return
        with self._lock:
            self._status = st

    def execute(self, c: dict) -> None:
        action, data = ACTIONS.get(c.get("kind")), dict(c.get("data") or {})
        log.info("команда от централата: %s %s", c.get("kind"), data.get("ssid", ""))  # никога паролата
        try:
            if c.get("kind") in self.handlers:
                res = self.handlers[c["kind"]](data)
            elif action is None:
                raise RuntimeError("непозната команда")
            else:
                res = self.run(action, {**data, "check_url": self.check_url})
        except Exception as e:  # noqa: BLE001
            # грешката на TimeoutExpired/CalledProcessError не съдържа stdin (паролата)
            res = {"ok": False, "error": str(e)[:200]}
        log.info("резултат: %s", "успешно" if res.get("ok") else res.get("error"))
        self.refresh()
        with self._lock:
            self._results[c["id"]] = {"id": c["id"], **res}
        self.wake()

    def loop(self, stop: threading.Event) -> None:
        self.refresh()
        while not stop.is_set():
            try:
                self.execute(self._q.get(timeout=REFRESH_S))
            except queue.Empty:
                self.refresh()
