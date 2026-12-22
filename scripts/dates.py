"""Date rules. Everything here is a pure function of its arguments."""

import calendar
from datetime import UTC, date, datetime, timedelta, tzinfo

from scripts.text import t

# How late an announcement may be if the bot was offline on the day.
CATCH_UP_DAYS = 3


def is_valid(month: int, day: int) -> bool:
    try:
        date(2000, month, day)  # A leap year, so February 29 is accepted.
    except ValueError:
        return False
    return True


def occurrence(month: int, day: int, year: int) -> date:
    """The day a birthday is celebrated on in a given year."""
    if (month, day) == (2, 29) and not calendar.isleap(year):
        return date(year, 2, 28)
    return date(year, month, day)


def next_occurrence(month: int, day: int, today: date) -> date:
    this_year = occurrence(month, day, today.year)
    return this_year if this_year >= today else occurrence(month, day, today.year + 1)


def last_occurrence(month: int, day: int, today: date) -> date:
    this_year = occurrence(month, day, today.year)
    return this_year if this_year <= today else occurrence(month, day, today.year - 1)


def due_occurrence(
    month: int, day: int, zone: tzinfo, set_at: datetime, now: datetime
) -> date | None:
    """
    The occurrence that should be announced now, if there is one.

    It is due from local midnight and for CATCH_UP_DAYS afterwards, but never if
    it had already passed when the user saved their birthday.

    Whether it has already been announced is for the caller to check.
    """
    today = now.astimezone(zone).date()
    latest = last_occurrence(month, day, today)
    if today - latest > timedelta(days=CATCH_UP_DAYS):
        return None
    if latest < set_at.astimezone(zone).date():
        return None
    return latest


def format_day(month: int, day: int) -> str:
    return t("date.format", month=t(f"months.{month}"), day=day)


def utcnow() -> datetime:
    return datetime.now(UTC)
