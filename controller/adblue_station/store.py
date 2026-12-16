"""Локална база на колонката (SQLite, WAL): карти, отворена сесия, опашка за изпращане."""
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (card TEXT PRIMARY KEY, registration TEXT NOT NULL, company TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS open_session (id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (
  id TEXT PRIMARY KEY, payload TEXT NOT NULL, created_at TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'pending', error TEXT);
CREATE INDEX IF NOT EXISTS ix_outbox_state ON outbox(state, created_at);
CREATE TABLE IF NOT EXISTS events (
  n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, run TEXT NOT NULL, at TEXT NOT NULL,
  kind TEXT NOT NULL, level TEXT NOT NULL, data TEXT NOT NULL, sent INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_events_sent ON events(sent, n);
"""


class Store:
    """Всяка нишка получава собствена връзка; записите са атомарни (BEGIN IMMEDIATE)."""

    def __init__(self, path: str):
        self.path = path
        self._local = threading.local()
        self._c().executescript(SCHEMA)
        cols = {r[1] for r in self._c().execute("PRAGMA table_info(cards)")}
        if "kind" not in cols:  # от 15.12.2026: калибровъчни карти от централата
            self._c().execute("ALTER TABLE cards ADD COLUMN kind TEXT NOT NULL DEFAULT 'vehicle'")
            self._c().execute("ALTER TABLE cards ADD COLUMN name TEXT NOT NULL DEFAULT ''")

    def _c(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=15, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=FULL")  # записът е на диска преди да продължим
            self._local.conn = c
        return c

    def _tx(self, fn):
        c = self._c()
        c.execute("BEGIN IMMEDIATE")
        try:
            r = fn(c)
            c.execute("COMMIT")
            return r
        except BaseException:
            c.execute("ROLLBACK")
            raise

    # -------------------------------------------------- meta
    def get(self, key: str, default=None):
        r = self._c().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def put(self, key: str, value, c: sqlite3.Connection | None = None):
        (c or self._c()).execute(
            "INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)))

    # -------------------------------------------------- карти
    def find_card(self, card: str) -> dict | None:
        r = self._c().execute("SELECT card, registration, company, kind, name FROM cards WHERE card=?",
                              (card,)).fetchone()
        return dict(r) if r else None

    def card_count(self) -> int:
        return self._c().execute("SELECT COUNT(*) FROM cards").fetchone()[0]

    def apply_cards(self, delta: dict) -> None:
        def run(c):
            if delta.get("full"):
                c.execute("DELETE FROM cards")
            c.executemany(
                "INSERT INTO cards(card,registration,company,kind,name) VALUES(?,?,?,?,?) "
                "ON CONFLICT(card) DO UPDATE SET registration=excluded.registration, company=excluded.company, "
                "kind=excluded.kind, name=excluded.name",
                [(x["card"], x["registration"], x.get("company", ""), x.get("kind") or "vehicle", x.get("name", ""))
                 for x in delta.get("upsert", [])])
            c.executemany("DELETE FROM cards WHERE card=?", [(n,) for n in delta.get("remove", [])])
            self.put("cards_rev", int(delta["rev"]), c)
        self._tx(run)

    # -------------------------------------------------- сесия
    def save_session(self, s: dict) -> None:
        self._c().execute("INSERT INTO open_session(id,data) VALUES(?,?) "
                          "ON CONFLICT(id) DO UPDATE SET data=excluded.data", (s["id"], json.dumps(s)))

    def open_sessions(self) -> list[dict]:
        return [json.loads(r[0]) for r in self._c().execute("SELECT data FROM open_session")]

    def close_session(self, sid: str, tx: dict) -> None:
        """Атомарно: зареждането влиза в опашката и сесията се затваря – никога и двете или нито едно."""
        def run(c):
            c.execute("INSERT OR IGNORE INTO outbox(id,payload,created_at) VALUES(?,?,?)",
                      (tx["id"], json.dumps(tx), datetime.now(timezone.utc).isoformat()))
            c.execute("DELETE FROM open_session WHERE id=?", (sid,))
        self._tx(run)

    # -------------------------------------------------- дневник на събитията
    def add_event(self, eid: str, run: str, at: str, kind: str, level: str, data: dict) -> None:
        def tx(c):
            c.execute("INSERT INTO events(id,run,at,kind,level,data) VALUES(?,?,?,?,?,?)",
                      (eid, run, at, kind, level, json.dumps(data, ensure_ascii=False, default=str)))
            c.execute("DELETE FROM events WHERE n <= (SELECT MAX(n) FROM events) - 5000")  # пази последните 5000
        self._tx(tx)

    def pending_events(self, limit: int = 200) -> list[dict]:
        return [{"id": r["id"], "at": r["at"], "kind": r["kind"], "level": r["level"], "data": json.loads(r["data"])}
                for r in self._c().execute("SELECT * FROM events WHERE sent=0 ORDER BY n LIMIT ?", (limit,))]

    def mark_events(self, sent: list[dict]) -> None:
        """Сравнява и часа: ако междувременно е поправен (shift_events), събитието се изпраща пак."""
        self._tx(lambda c: c.executemany("UPDATE events SET sent=1 WHERE id=? AND at=?",
                                         [(e["id"], e["at"]) for e in sent]))

    def shift_events(self, run: str, seconds: float) -> None:
        """Часовникът е поправен: събитията от това пускане се местят и се изпращат отново."""
        def tx(c):
            for r in c.execute("SELECT id, at FROM events WHERE run=?", (run,)).fetchall():
                at = (datetime.fromisoformat(r["at"]) + timedelta(seconds=seconds)).isoformat(timespec="seconds")
                c.execute("UPDATE events SET at=?, sent=0 WHERE id=?", (at, r["id"]))
        self._tx(tx)

    # -------------------------------------------------- опашка
    def pending(self, limit: int = 500) -> list[dict]:
        return [json.loads(r[0]) for r in self._c().execute(
            "SELECT payload FROM outbox WHERE state='pending' ORDER BY created_at LIMIT ?", (limit,))]

    def pending_count(self) -> int:
        return self._c().execute("SELECT COUNT(*) FROM outbox WHERE state='pending'").fetchone()[0]

    def mark(self, accepted: list[str], rejected: list[dict]) -> None:
        def run(c):
            c.executemany("UPDATE outbox SET state='sent' WHERE id=?", [(i,) for i in accepted])
            c.executemany("UPDATE outbox SET state='rejected', error=? WHERE id=?",
                          [(r.get("error", ""), r.get("id", "")) for r in rejected])
        self._tx(run)
