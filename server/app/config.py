import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    cookie_secure: bool = True
    session_hours: int = 12
    sync_interval_s: int = 600
    display_tz: str = "Europe/Sofia"


def normalize_db_url(url: str) -> str:
    # Render/Heroku дават postgres:// или postgresql:// – SQLAlchemy иска драйвера изрично.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def load_settings() -> Settings:
    return Settings(
        database_url=normalize_db_url(os.environ.get("DATABASE_URL", "sqlite:///./adblue.db")),
        cookie_secure=os.environ.get("COOKIE_SECURE", "1") == "1",
        session_hours=int(os.environ.get("SESSION_HOURS", "12")),
        sync_interval_s=int(os.environ.get("SYNC_INTERVAL_S", "600")),
        display_tz=os.environ.get("DISPLAY_TZ", "Europe/Sofia"),
    )
