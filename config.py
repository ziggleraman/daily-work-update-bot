"""Settings read from environment variables (optionally from a .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime
from core.clock import zone

try:                                   # python-dotenv is optional at import time
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:                    # pragma: no cover
    pass


def _csv(value: str) -> tuple[str, ...]:
    return tuple(v.strip() for v in value.split(",") if v.strip())


def _hhmm(value: str, default: str) -> str:
    """Accept 'H:MM' / 'HH:MM'; fall back to the default on typos rather than crashing at start-up."""
    try:
        h, m = value.strip().split(":")
        if 0 <= int(h) <= 23 and 0 <= int(m) <= 59:
            return f"{int(h):02d}:{int(m):02d}"
    except ValueError:
        pass
    return default


def _flag(value: str, default: bool) -> bool:
    v = value.strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    return default


def _port(value: str) -> int:
    try:
        n = int(value)
        return n if 1 <= n <= 65535 else 5000
    except ValueError:
        return 5000


def _workdays(value: str) -> tuple[int, ...]:
    days = tuple(sorted({int(v) for v in _csv(value) if v.isdigit() and 0 <= int(v) <= 6}))
    return days or (0, 1, 2, 3, 4)


@dataclass(frozen=True)
class Settings:
    slack_bot_token: str = ""
    slack_app_token: str = ""
    slack_signing_secret: str = ""
    manager_ids: tuple[str, ...] = ()
    web_base_url: str = "http://localhost:5000"
    secret_key: str = "dev-only-change-me"
    timezone: str = "UTC"
    store_backend: str = "sqlite"
    database_path: str = "data/updates.db"
    reminder_time: str = "09:30"          # morning "please send your update" message
    followup_time: str = "11:30"          # second nudge, only to people still missing
    summary_time: str = "12:00"           # daily summary for managers
    workdays: tuple[int, ...] = (0, 1, 2, 3, 4)   # Monday=0 ... Sunday=6
    scheduler_enabled: bool = True
    environment: str = "development"      # "production" refuses to start with an insecure secret key
    host: str = "127.0.0.1"
    port: int = 5000
    trust_proxy: bool = False             # true when running behind nginx / a load balancer that sets X-Forwarded-*
    log_level: str = "INFO"
    extras: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ.get
        return cls(
            slack_bot_token=env("SLACK_BOT_TOKEN", ""),
            slack_app_token=env("SLACK_APP_TOKEN", ""),
            slack_signing_secret=env("SLACK_SIGNING_SECRET", ""),
            manager_ids=_csv(env("MANAGER_SLACK_IDS", "")),
            web_base_url=env("WEB_BASE_URL", "http://localhost:5000").rstrip("/"),
            secret_key=env("FLASK_SECRET_KEY", "dev-only-change-me"),
            timezone=env("TIMEZONE", "UTC"),
            store_backend=env("STORE_BACKEND", "sqlite").lower(),
            database_path=env("DATABASE_PATH", "data/updates.db"),
            reminder_time=_hhmm(env("REMINDER_TIME", "09:30"), "09:30"),
            followup_time=_hhmm(env("FOLLOWUP_TIME", "11:30"), "11:30"),
            summary_time=_hhmm(env("SUMMARY_TIME", "12:00"), "12:00"),
            workdays=_workdays(env("WORKDAYS", "0,1,2,3,4")),
            scheduler_enabled=_flag(env("SCHEDULER_ENABLED", "true"), True),
            environment=env("APP_ENV", "development").strip().lower(),
            host=env("HOST", "127.0.0.1"),
            port=_port(env("PORT", "5000")),
            trust_proxy=_flag(env("TRUST_PROXY", "false"), False),
            log_level=env("LOG_LEVEL", "INFO").strip().upper(),
        )

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def https(self) -> bool:
        return self.web_base_url.lower().startswith("https://")

    def today(self) -> date:
        return datetime.now(zone(self.timezone)).date()
