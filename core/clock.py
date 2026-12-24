"""One place for 'now', so every store stamps times the same way (UTC, naive).

``set_now`` lets tests and the demo-data seeder simulate the passing of time (history on past days)."""
import logging
from datetime import datetime, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

log = logging.getLogger(__name__)
_fixed: datetime | None = None


def now_utc() -> datetime:
    if _fixed is not None:
        return _fixed
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def set_now(value: datetime | None) -> None:
    """Freeze the clock at ``value`` (naive UTC); ``None`` returns to the real clock."""
    global _fixed
    _fixed = value


@lru_cache(maxsize=16)
def zone(name: str) -> ZoneInfo:
    """Time zone by name. An unknown name (or a Windows PC without the 'tzdata' package) falls back to UTC with a warning,
    instead of crashing the whole app."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        log.warning("Time zone %r not found (on Windows run: pip install tzdata). Using UTC instead.", name)
        return timezone.utc
