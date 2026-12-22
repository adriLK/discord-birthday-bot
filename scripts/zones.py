"""Time zone lookup, validation and search."""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo, available_timezones

from scripts.text import t

logger = logging.getLogger("discord_bot.zones")

DEFAULT = "UTC"

# Built once on import, because listing the zones is too slow to do per keystroke.
NAMES = sorted(available_timezones() - {"Factory", "localtime", "posixrules"})
_BY_LOWER = {name.lower(): name for name in NAMES}

# Shown before the user has typed anything.
_COMMON = (
    "UTC",
    "America/Los_Angeles",
    "America/Denver",
    "America/Chicago",
    "America/New_York",
    "America/Sao_Paulo",
    "Europe/London",
    "Europe/Paris",
    "Europe/Berlin",
    "Africa/Johannesburg",
    "Asia/Dubai",
    "Asia/Kolkata",
    "Asia/Manila",
    "Asia/Singapore",
    "Asia/Seoul",
    "Asia/Tokyo",
    "Australia/Sydney",
    "Pacific/Auckland",
)


def canonical(text: str) -> str | None:
    """The correctly spelled zone name, or None if there is no such zone."""
    return _BY_LOWER.get(text.strip().lower().replace(" ", "_"))


_reported: set[str] = set()


def resolve(user_zone: str | None, server_zone: str | None) -> ZoneInfo:
    """User's zone, then the server's, then UTC."""
    for name in (user_zone, server_zone):
        if not name:
            continue
        try:
            return ZoneInfo(name)
        except (KeyError, ValueError):
            # A tzdata update can retire a name that was valid when it was saved.
            if name not in _reported:  # Once, not on every check.
                _reported.add(name)
                logger.warning(t("terminal.announce.unknown_zone", zone=repr(name)))
    return ZoneInfo(DEFAULT)


def search(text: str, limit: int) -> list[str]:
    query = text.strip().lower().replace(" ", "_")
    if not query:
        return list(_COMMON[:limit])

    def rank(name: str) -> tuple[bool, bool, bool, str]:
        full, city = name.lower(), name.lower().rsplit("/", 1)[-1]
        exact = query in (full, city)
        starts = city.startswith(query) or full.startswith(query)
        return (not exact, not starts, name not in _COMMON, name)

    return sorted((name for name in NAMES if query in name.lower()), key=rank)[:limit]


def label(name: str, now: datetime) -> str:
    there = now.astimezone(ZoneInfo(name))
    weekday = t(f"weekdays.{there.weekday()}")
    return t("zone.suggestion", zone=name, weekday=weekday, time=f"{there:%H:%M}")
