from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger, Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, MetaData,
    String, Table, Text, create_engine, insert, inspect, select, text,
)
from sqlalchemy.engine import Engine

metadata = MetaData()

companies = Table(
    "companies", metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String(200), nullable=False, unique=True),
)

sites = Table(
    "sites", metadata,
    Column("id", Integer, primary_key=True),
    Column("name", String(200), nullable=False, unique=True),
)

cards = Table(
    "cards", metadata,
    Column("card_number", String(10), primary_key=True),
    Column("registration", String(20), nullable=False),
    Column("company_id", Integer, ForeignKey("companies.id"), nullable=True),
    Column("active", Boolean, nullable=False, default=True),
    Column("note", Text, nullable=False, default=""),
    # vehicle = зареждане на МПС; calibration = пуска режим КАЛИБРАЦИЯ на колонката (името е в note)
    Column("kind", String(20), nullable=False, default="vehicle", server_default="vehicle"),
    Column("legacy_number", String(40), nullable=True),
    # Глобален пореден номер на промяната – за делта синхронизация към колонките.
    Column("rev", BigInteger, nullable=False, index=True),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("updated_by", String(100), nullable=False, default=""),
)

devices = Table(
    "devices", metadata,
    Column("id", String(64), primary_key=True),
    Column("name", String(200), nullable=False),
    Column("site_id", Integer, ForeignKey("sites.id"), nullable=False),
    Column("key_hash", String(64), nullable=False, unique=True),
    Column("active", Boolean, nullable=False, default=True),
    Column("last_seen_at", DateTime(timezone=True), nullable=True),
    Column("last_cards_rev", BigInteger, nullable=True),
    Column("sw_version", String(50), nullable=True),
    Column("last_status", Text, nullable=True),
    # Отдалечен достъп (Tailscale) е разрешен до този момент (UTC); NULL = затворен. Колонката го затваря сама.
    Column("remote_until", DateTime(timezone=True), nullable=True),
)

transactions = Table(
    "transactions", metadata,
    # Пореден номер при получаване – курсор за инкрементално теглене от външни системи.
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("id", String(36), nullable=False, unique=True),  # UUID, генериран от колонката
    Column("device_id", String(64), ForeignKey("devices.id"), nullable=True),  # NULL = внос от старата система
    Column("site_id", Integer, ForeignKey("sites.id"), nullable=True),
    Column("card_number", String(10), nullable=False),
    Column("registration", String(20), nullable=False, default=""),
    Column("company_name", String(200), nullable=False, default=""),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("ended_at", DateTime(timezone=True), nullable=True),
    Column("volume_ml", Integer, nullable=False),
    Column("pulses", BigInteger, nullable=True),
    Column("pulses_per_liter", Float, nullable=True),
    Column("flow_s", Float, nullable=True),  # секунди реален поток (първи → последен импулс), за среден дебит
    Column("stop_reason", String(40), nullable=False, default=""),
    Column("flags", String(400), nullable=False, default=""),
    Column("status", String(20), nullable=False, default="completed"),
    Column("received_at", DateTime(timezone=True), nullable=False),
    Index("ix_transactions_started_at", "started_at"),
    Index("ix_transactions_card", "card_number"),
)

# Дневник на събитията от колонките (спрян ток, четец, дисплей, разходомер, връзка …) – виж events.py
device_events = Table(
    "device_events", metadata,
    Column("id", String(36), primary_key=True),  # UUID от колонката
    Column("device_id", String(64), ForeignKey("devices.id"), nullable=False),
    Column("at", DateTime(timezone=True), nullable=False),
    Column("kind", String(40), nullable=False),
    Column("level", String(10), nullable=False),  # info | warn | error
    Column("data", Text, nullable=False),
    Column("received_at", DateTime(timezone=True), nullable=False),
    Index("ix_device_events_at", "at"),
)

api_clients = Table(
    "api_clients", metadata,
    Column("id", String(64), primary_key=True),
    Column("name", String(200), nullable=False),
    Column("key_hash", String(64), nullable=False, unique=True),
    Column("active", Boolean, nullable=False, default=True),
    Column("last_used_at", DateTime(timezone=True), nullable=True),
)

users = Table(
    "users", metadata,
    Column("id", Integer, primary_key=True),
    Column("username", String(100), nullable=False, unique=True),
    Column("password_hash", String(200), nullable=False),
    Column("role", String(20), nullable=False, default="viewer"),  # admin | viewer
    Column("active", Boolean, nullable=False, default=True),
)

sessions = Table(
    "sessions", metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id"), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
)

device_backups = Table(
    "device_backups", metadata,
    Column("id", String(36), primary_key=True),
    Column("device_id", String(64), ForeignKey("devices.id"), nullable=False, index=True),
    Column("hash", String(64), nullable=False),
    Column("data", Text, nullable=False),  # калибрация и настройки – без ключове и пароли
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("seen_at", DateTime(timezone=True), nullable=False),  # последно потвърдено от колонката
)

device_commands = Table(
    "device_commands", metadata,
    Column("id", String(36), primary_key=True),
    Column("device_id", String(64), ForeignKey("devices.id"), nullable=False, index=True),
    Column("kind", String(30), nullable=False),
    Column("target", String(64), nullable=False, default=""),  # име на мрежата – за показване
    Column("payload", Text, nullable=False, default=""),       # изтрива се след изпълнение (има парола)
    Column("created_by", String(100), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("done_at", DateTime(timezone=True), nullable=True),
    Column("ok", Boolean, nullable=True),
    Column("result", Text, nullable=False, default=""),
)

# Резервоар на колонката: обем, доливания и зададено ниво (виж tanks.py). Нова таблица – create_all я създава сама.
tank_log = Table(
    "tank_log", metadata,
    Column("id", Integer, primary_key=True),
    Column("device_id", String(64), ForeignKey("devices.id"), nullable=False, index=True),
    Column("at", DateTime(timezone=True), nullable=False),
    Column("kind", String(20), nullable=False),  # capacity | refill | level | transfer (от външен съд)
    Column("liters", Float, nullable=False),
    Column("note", Text, nullable=False, default=""),
    Column("created_by", String(100), nullable=False),
)

# Външни съдове с AdBlue до резервоара (кубове, варели) – виж tanks.py. Нови таблици – create_all ги създава сама.
tank_vessels = Table(
    "tank_vessels", metadata,
    Column("id", Integer, primary_key=True),
    Column("device_id", String(64), ForeignKey("devices.id"), nullable=False, index=True),
    Column("number", Integer, nullable=False),            # пореден № за колонката – с него се показва
    Column("capacity_l", Float, nullable=False),
    Column("level_l", Float, nullable=False),              # колко остава в съда
    Column("note", Text, nullable=False, default=""),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("created_by", String(100), nullable=False),
    Column("closed_at", DateTime(timezone=True)),          # излят докрай или махнат – вече не се показва
    Column("closed_how", String(20)),                      # emptied | removed
)

vessel_log = Table(
    "vessel_log", metadata,
    Column("id", Integer, primary_key=True),
    Column("vessel_id", Integer, ForeignKey("tank_vessels.id"), nullable=False, index=True),
    Column("device_id", String(64), ForeignKey("devices.id"), nullable=False, index=True),
    Column("at", DateTime(timezone=True), nullable=False),
    Column("kind", String(20), nullable=False),  # added | transfer | removed
    Column("liters", Float, nullable=False),
    Column("note", Text, nullable=False, default=""),
    Column("created_by", String(100), nullable=False),
)

meta = Table(
    "meta", metadata,
    Column("key", String(50), primary_key=True),
    Column("value", BigInteger, nullable=False),
)

audit_log = Table(
    "audit_log", metadata,
    Column("id", Integer, primary_key=True),
    Column("at", DateTime(timezone=True), nullable=False),
    Column("actor", String(100), nullable=False),
    Column("action", String(50), nullable=False),
    Column("detail", Text, nullable=False),
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt: datetime | None) -> datetime | None:
    """SQLite връща naive datetime – винаги записваме UTC, затова го маркираме като UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def make_engine(url: str) -> Engine:
    kwargs = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_engine(url, **kwargs)


CARD_KINDS = ("vehicle", "calibration")


def _migrate(engine: Engine) -> None:
    """Добавя нови колони към съществуващи таблици (create_all не го прави)."""
    insp = inspect(engine)
    if "kind" not in {c["name"] for c in insp.get_columns("cards")}:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE cards ADD COLUMN kind VARCHAR(20) NOT NULL DEFAULT 'vehicle'"))
    if "remote_until" not in {c["name"] for c in insp.get_columns("devices")}:
        ts = "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "DATETIME"
        with engine.begin() as conn:
            conn.execute(text(f"ALTER TABLE devices ADD COLUMN remote_until {ts}"))


def _migrate_flow(engine: Engine) -> None:
    if "flow_s" not in {c["name"] for c in inspect(engine).get_columns("transactions")}:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE transactions ADD COLUMN flow_s FLOAT"))


def init_db(engine: Engine) -> None:
    metadata.create_all(engine)
    _migrate(engine)
    _migrate_flow(engine)
    with engine.begin() as conn:
        if conn.execute(select(meta.c.key).where(meta.c.key == "card_rev")).first() is None:
            conn.execute(insert(meta).values(key="card_rev", value=0))
