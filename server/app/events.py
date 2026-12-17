"""Дневник на събитията от колонките: приемане (по id, повторното изпращане обновява) и текстове за показване."""
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import insert, select, update
from sqlalchemy.engine import Connection

from . import db

LEVELS = ("info", "warn", "error")
IFACE = {"wlan0": "Wi-Fi", "wwan0": "4G (SIM)", "eth0": "кабел"}
REASONS = {"unknown_or_blocked": "непозната или спряна карта", "pump_rest": "помпата почива"}


def _dur(seconds) -> str:
    s = int(seconds or 0)
    if s < 60:
        return f"{s} сек."
    if s < 3600:
        return f"{round(s / 60)} мин."
    h, m = divmod(round(s / 60), 60)
    return f"{h} ч. {m} мин."


def _after_stop(d: dict, at: datetime, tz) -> str:
    try:
        last = datetime.fromisoformat(d["last_alive"])
    except (KeyError, TypeError, ValueError):
        return ""
    off = (at - last).total_seconds()
    return f"последен знак преди спирането: {last.astimezone(tz):%d.%m.%Y %H:%M}" + (f"; не е работила около {_dur(off)}" if off > 0 else "")


def _who(d: dict, at, tz) -> str:
    return " · ".join(x for x in (d.get("registration", ""), f"карта {d['card']}" if d.get("card") else "",
                                  f"{float(d.get('liters') or 0):.2f} L") if x)


def _lasted(d: dict, at, tz) -> str:
    return f"прекъсването е продължило {_dur(d.get('seconds'))}"


def _n(x) -> str:
    try:
        return f"{float(x):.1f}".replace(".", ",")
    except (TypeError, ValueError):
        return "?"


def _hint(text: str):
    return lambda d, at, tz: text


KINDS = {
    "start": ("Първо пускане с дневник", _hint("")),
    "power_loss": ("Спрян ток", _after_stop),
    "reboot": ("Рестарт на контролера (нормален)", _after_stop),
    "program_crash": ("Програмата е спряла неочаквано", _after_stop),
    "program_restart": ("Програмата е пусната отново", _after_stop),
    "program_error": ("Грешка в програмата", lambda d, at, tz: str(d.get("error", ""))),
    "rfid_lost": ("Четецът на карти не работи", _hint("провери USB кабела на четеца")),
    "rfid_ok": ("Четецът на карти работи отново", _lasted),
    "display_lost": ("Дисплеят не отговаря", _hint("провери захранването и кабела RS485 на дисплея")),
    "display_ok": ("Дисплеят работи отново", _lasted),
    "cloud_lost": ("Няма връзка с платформата", _hint("зарежданията се пазят в колонката и се изпращат после")),
    "cloud_ok": ("Връзката с платформата е възстановена", _lasted),
    "net_lost": ("Няма интернет (нито Wi-Fi, нито 4G)", _hint("")),
    "net_ok": ("Интернетът е възстановен", _lasted),
    "net_switch": ("Смяна на връзката", lambda d, at, tz: f"{IFACE.get(d.get('old'), d.get('old'))} → {IFACE.get(d.get('new'), d.get('new'))}"),
    "sim_lost": ("SIM картата (4G) не е свързана", _hint("")),
    "sim_ok": ("SIM картата (4G) е свързана отново", _lasted),
    "undervoltage": ("Ниско захранващо напрежение", _hint("провери захранването на контролера")),
    "undervoltage_seen": ("Имало е кратък спад на напрежението", _hint("провери захранването на контролера")),
    "undervoltage_ok": ("Напрежението е нормално", _lasted),
    "hot": ("Контролерът прегрява", lambda d, at, tz: f"{d.get('celsius', '?')} °C"),
    "hot_ok": ("Температурата е нормална", _lasted),
    "disk_low": ("Малко свободно място на картата", lambda d, at, tz: f"{d.get('free_mb', '?')} MB"),
    "disk_ok": ("Свободното място е достатъчно", _hint("")),
    "clock_fixed": ("Часовникът е сверен", lambda d, at, tz: f"беше {'назад' if (d.get('seconds') or 0) > 0 else 'напред'} с {_dur(abs(d.get('seconds') or 0))}"),
    "no_flow": ("Няма дебит след пускане", lambda d, at, tz: "дебит 0 L/min · " + _who(d, at, tz) + " – помпата е пусната, но не е отчетен поток (не е налято, помпата или разходомерът не работят)"),
    "low_flow": ("Нисък дебит", lambda d, at, tz: f"{_n(d.get('lpm'))} L/min при обичайно {_n(d.get('usual_lpm'))} L/min ({d.get('pct')} %) · "
                 + _who(d, at, tz) + f" · обичайният е от последните {d.get('samples')} зареждания"),
    "flow_sensor_suspect": ("Разходомерът вероятно не отчита", lambda d, at, tz: f"{d.get('count')} поредни карти без нито един импулс; последна: {_who(d, at, tz)}"),
    "implausible_flow": ("Нереален дебит – смущения по разходомера", _who),
    "pulse_loss": ("Изпуснати импулси от разходомера", _who),
    "meter_channel_mismatch": ("Двата канала на разходомера се различават",
                               lambda d, at, tz: f"{d.get('pulses')} / {d.get('check_pulses')} импулса · {_who(d, at, tz)}"),
    "uncommanded_flow": ("Импулси от разходомера при спряна помпа", lambda d, at, tz: f"{d.get('pulses')} импулса – смущение или теч"),
    "max_liters": ("Спряно: достигнат лимит литри", _who),
    "max_time": ("Спряно: достигнато максимално време", _who),
    "pump_duty_limit": ("Спряно: помпата трябва да почива", _who),
    "fill_interrupted": ("Прекъснато зареждане при спиране", _who),
    "card_rejected": ("Отказана карта", lambda d, at, tz: f"{d.get('card', '')} – {REASONS.get(d.get('reason'), d.get('reason'))}"),
    "calibration_saved": ("Нова калибрация", lambda d, at, tz: f"{d.get('by', '')}: {d.get('old')} → {d.get('new')} имп/L"),
}


def store_events(conn: Connection, device_id: str, items: list[dict], now: datetime) -> None:
    """Негодно събитие се пропуска – не бива да спира синхронизацията на зарежданията."""
    t = db.device_events
    for e in items:
        try:
            at = datetime.fromisoformat(e["at"])
            at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
            eid, kind = str(e["id"]), str(e["kind"])[:40]
            data = e.get("data") if isinstance(e.get("data"), dict) else {}
            vals = {"at": at.astimezone(timezone.utc), "kind": kind,
                    "level": e.get("level") if e.get("level") in LEVELS else "info",
                    "data": json.dumps(data, ensure_ascii=False, default=str)[:4000], "received_at": now}
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if not 1 <= len(eid) <= 36:
            continue
        owner = conn.execute(select(t.c.device_id).where(t.c.id == eid)).scalar()
        if owner is None:
            conn.execute(insert(t).values(id=eid, device_id=device_id, **vals))
        elif owner == device_id:
            conn.execute(update(t).where(t.c.id == eid).values(**vals))


def list_events(conn: Connection, tz, date_from=None, date_to=None, level: str = "", q: str = "", limit: int = 500) -> dict:
    t = db.device_events
    stmt = select(t, db.devices.c.name.label("device")).join(db.devices, t.c.device_id == db.devices.c.id)
    if date_from:
        stmt = stmt.where(t.c.at >= datetime.combine(date_from, datetime.min.time(), tz).astimezone(timezone.utc))
    if date_to:
        stmt = stmt.where(t.c.at < datetime.combine(date_to + timedelta(days=1), datetime.min.time(), tz).astimezone(timezone.utc))
    if level == "problem":
        stmt = stmt.where(t.c.level.in_(("warn", "error")))
    elif level:
        stmt = stmt.where(t.c.level == level)
    words, rows, more = q.lower().split(), [], False
    for r in conn.execute(stmt.order_by(t.c.at.desc(), t.c.received_at.desc()).limit(20_000)):
        at = db.as_utc(r.at)
        title, fn = KINDS.get(r.kind, (r.kind, lambda d, at, tz: ""))
        try:
            text = fn(json.loads(r.data), at, tz)
        except (ValueError, TypeError, KeyError):
            text = ""
        hay = f"{title} {text} {r.device}".lower()
        if not all(w in hay for w in words):
            continue
        if len(rows) >= limit:
            more = True
            break
        rows.append({"id": r.id, "at": at.isoformat(), "device": r.device, "kind": r.kind, "level": r.level,
                     "title": title, "text": text})
    return {"rows": rows, "has_more": more}
