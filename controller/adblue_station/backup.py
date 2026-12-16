"""Копие на данните на колонката в централата и връщането им (уеб → Колонки → Данни → Възстанови).

Копието съдържа калибрацията и настройките за зареждане/помпа. Картите и зарежданията и без това са в централата.
Ключът на колонката, паролите и адресите НЕ влизат в копието.

При всяка синхронизация се праща само отпечатък; целите данни – когато централата ги поиска (няма ги или са други).
"""
import hashlib
import json
import logging
import time

log = logging.getLogger("backup")
SECTIONS = ("dispense", "duty", "calibration")


class DataBackup:
    def __init__(self, store, raw_cfg: dict, run=None, busy_fn=lambda: False, sleep=time.sleep):
        self.store, self.run, self.busy_fn, self.sleep = store, run, busy_fn, sleep
        self.settings = {k: raw_cfg[k] for k in SECTIONS if isinstance(raw_cfg.get(k), dict)}
        self.wanted = False
        self.wake = lambda: None

    def snapshot(self) -> dict:
        return {"calibration": self.store.get("calibration"), "settings": self.settings}

    def payload(self) -> dict:
        """Добавя се към синхронизацията."""
        data = self.snapshot()
        h = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        return {"backup_hash": h, **({"backup": data} if self.wanted else {})}

    def on_reply(self, d: dict) -> None:
        want = bool(d.get("backup_want"))
        if want and not self.wanted:
            self.wake()  # изпраща го веднага, не след минута
        self.wanted = want

    def restore(self, data: dict) -> dict:
        """Изпълнява се от нишката за команди. Повторното изпълнение е безопасно (нищо не се променя втори път)."""
        cal, settings = data.get("calibration"), data.get("settings") or {}
        if cal is not None and not (isinstance(cal, dict) and isinstance(cal.get("pulses_per_liter"), (int, float))
                                    and 5 <= cal["pulses_per_liter"] <= 1000 and cal.get("id")):
            return {"ok": False, "error": "невалидна калибрация в копието"}
        for _ in range(100):  # до 5 минути изчакване
            if not self.busy_fn():
                break
            self.sleep(3)
        else:
            return {"ok": False, "error": "в момента се зарежда – опитайте пак"}
        restart = False
        if settings and settings != self.settings:
            if self.run is None:
                return {"ok": False, "error": "колонката не може да сменя настройките си"}
            res = self.run("restore", settings)  # първо настройките: ако се откажат, нищо друго не се пипа
            if not res.get("ok"):
                return {"ok": False, "error": res.get("error", "настройките не са приети")}
            restart = bool(res.get("restart"))
        self.store.put("calibration", cal or {})
        self.store.put("cards_rev", 0)  # следващата синхронизация тегли пълния списък с карти
        log.warning("данните са възстановени от централата: %s", (cal or {}).get("id", "начална калибрация"))
        return {"ok": True, "restart": restart}
