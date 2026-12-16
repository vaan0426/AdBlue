"""Синхронизация с централата: една заявка на всеки sync_interval_s (през SIM)."""
import gzip
import json
import logging
import threading
import time
import urllib.request
from datetime import datetime, timezone

from . import VERSION

log = logging.getLogger("sync")
BATCH = 500


def http_post(url: str, body: dict, headers: dict, timeout: float = 60) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json", "Accept-Encoding": "gzip",
        "User-Agent": f"adblue-station/{VERSION}", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
    return json.loads(raw)


class SyncClient:
    def __init__(self, cfg, store, status_fn, post=http_post, on_reply=None, results_fn=None, extra_fn=None):
        self.cfg, self.store, self.status_fn, self.post = cfg, store, status_fn, post
        self.last_ok: float | None = None  # monotonic на последната успешна синхронизация
        self.interval = float(cfg.sync_interval_s)
        self.on_reply = on_reply  # получава целия отговор на централата (напр. remote_until)
        self.results_fn = results_fn or (lambda: [])  # резултати от команди (net.py)
        self.extra_fn = extra_fn or (lambda: {})      # допълнителни полета (backup.py)
        self.wake = threading.Event()  # set() = синхронизирай веднага

    def cloud_state(self) -> tuple[float | None, float]:
        """За дневника: последен успех и след колко секунди без връзка се смята за прекъсване."""
        return self.last_ok, max(300.0, 3 * self.interval)

    def sync_once(self) -> float:
        """Една синхронизация. Връща след колко секунди да е следващата."""
        batch = self.store.pending(BATCH)
        events = self.store.pending_events()
        body = {"cards_rev": int(self.store.get("cards_rev", 0)), "sw_version": VERSION,
                "transactions": batch, "events": events, "status": self.status_fn(),
                "command_results": self.results_fn(), **self.extra_fn()}
        d = self.post(f"{self.cfg.server_url.rstrip('/')}/api/device/v1/sync", body,
                      {"Authorization": f"Bearer {self.cfg.device_key}"})
        self.store.mark(d["accepted"], d["rejected"])
        for r in d["rejected"]:
            log.error("централата отхвърли зареждане %s: %s", r.get("id"), r.get("error"))
        if d.get("events_ok"):  # по-стара централа не познава събитията – остават да чакат
            self.store.mark_events(events)
        self.store.apply_cards(d["cards"])
        self.store.put("last_sync", datetime.now(timezone.utc).isoformat(timespec="seconds"))
        if self.on_reply:
            try:
                self.on_reply(d)
            except Exception:  # noqa: BLE001 – не бива да спира синхронизацията
                log.exception("обработка на отговора на централата")
        self.last_ok = time.monotonic()
        self.interval = float(d.get("next_sync_s", self.cfg.sync_interval_s))
        c = d["cards"]
        log.info("синхронизация: изпратени %d, карти %s (+%d/-%d), rev %s", len(d["accepted"]),
                 "пълен списък" if c["full"] else "промени", len(c["upsert"]), len(c["remove"]), c["rev"])
        if len(batch) == BATCH or len(events) == 200:
            return 5  # има още за изпращане
        return self.interval

    def run(self, stop: threading.Event):
        backoff = 30.0
        while not stop.is_set():
            try:
                wait = self.sync_once()
                backoff = 30.0
            except Exception as e:  # noqa: BLE001 – без връзка: опитваме пак, данните чакат в опашката
                log.warning("синхронизация неуспешна (%s) – нов опит след %d s", e, backoff)
                wait = backoff
                backoff = min(backoff * 2, float(self.cfg.sync_interval_s))
            end = time.monotonic() + wait
            while not stop.is_set() and (left := end - time.monotonic()) > 0:
                if self.wake.wait(min(left, 1.0)):
                    break
            self.wake.clear()
