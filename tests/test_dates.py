from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from birthdays import dates, zones

LONG_AGO = datetime(2000, 1, 1, tzinfo=UTC)


def at(text, zone="UTC"):
    return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(zone)).astimezone(UTC)


def due(month, day, now, zone="UTC", set_at=LONG_AGO):
    return dates.due_occurrence(month, day, ZoneInfo(zone), set_at, now)


@pytest.mark.parametrize("month,day", [(1, 1), (1, 31), (2, 29), (4, 30), (12, 31)])
def test_valid_dates(month, day):
    assert dates.is_valid(month, day)


@pytest.mark.parametrize("month,day", [(2, 30), (4, 31), (6, 31), (13, 1), (1, 0), (1, 32)])
def test_invalid_dates(month, day):
    assert not dates.is_valid(month, day)


@pytest.mark.parametrize(
    "year,expected",
    [(2027, (2, 28)), (2028, (2, 29)), (2100, (2, 28)), (2400, (2, 29))],
)
def test_leap_day(year, expected):
    assert dates.occurrence(2, 29, year) == date(year, *expected)


def test_every_birthday_against_a_brute_force_calendar():
    """Walk 9 years day by day and compare with the obvious slow answer."""
    start, end = date(2025, 1, 1), date(2033, 12, 31)
    days = [start + timedelta(n) for n in range((end - start).days + 1)]
    birthdays = {(d.month, d.day) for d in days}
    assert len(birthdays) == 366

    for month, day in birthdays:
        celebrated = [
            d
            for d in days
            if (d.month, d.day) == (month, day)
            or (
                (month, day) == (2, 29)
                and (d.month, d.day) == (2, 28)
                and (d + timedelta(1)).day == 1
            )
        ]
        for earlier, later in zip(celebrated, celebrated[1:]):
            just_after = earlier + timedelta(1)
            just_before = later - timedelta(1)
            assert dates.next_occurrence(month, day, earlier) == earlier
            assert dates.next_occurrence(month, day, just_after) == later
            assert dates.last_occurrence(month, day, just_before) == earlier
            assert dates.last_occurrence(month, day, later) == later


@pytest.mark.parametrize(
    "zone,utc_midnight",
    [
        ("Asia/Tokyo", "2026-12-19T15:00"),
        ("America/Los_Angeles", "2026-12-20T08:00"),
        ("Asia/Kolkata", "2026-12-19T18:30"),
        ("Asia/Kathmandu", "2026-12-19T18:15"),
        ("Pacific/Kiritimati", "2026-12-19T10:00"),
        ("Etc/GMT+12", "2026-12-20T12:00"),
    ],
)
def test_due_exactly_at_local_midnight(zone, utc_midnight):
    midnight = at(utc_midnight)
    assert due(12, 20, midnight - timedelta(microseconds=1), zone) is None
    assert due(12, 20, midnight, zone) == date(2026, 12, 20)


def test_tokyo_server_is_not_early_for_los_angeles_user():
    tokyo_midnight = at("2026-12-20T00:00", "Asia/Tokyo")
    assert due(12, 20, tokyo_midnight, "Asia/Tokyo")
    assert due(12, 20, tokyo_midnight, "America/Los_Angeles") is None


@pytest.mark.parametrize("year_day", ["2027-01-15", "2027-07-15"])
def test_every_zone_starts_its_day_on_a_quarter_hour(year_day):
    """The assumption behind checking every 15 minutes."""
    month, day = map(int, year_day.split("-")[1:])
    for name in zones.NAMES:
        midnight = at(f"{year_day}T00:00", name)
        assert midnight.minute % 15 == 0 and midnight.second == 0, name
        assert due(month, day, midnight, name), name
        assert not due(month, day, midnight - timedelta(minutes=15), name), name


def test_dst_moves_midnight_in_utc():
    assert at("2027-03-14T00:00", "America/Los_Angeles").hour == 8
    assert at("2027-03-15T00:00", "America/Los_Angeles").hour == 7
    assert due(3, 15, at("2027-03-15T07:00"), "America/Los_Angeles")


def test_day_whose_midnight_does_not_exist():
    # Chile moves its clocks from 00:00 straight to 01:00.
    first_moment = at("2026-09-06T04:00")
    assert first_moment.astimezone(ZoneInfo("America/Santiago")).hour == 1
    assert due(9, 6, first_moment, "America/Santiago")
    assert not due(9, 6, first_moment - timedelta(seconds=1), "America/Santiago")


def test_catch_up_window():
    assert due(12, 20, at("2026-12-23T23:59")) == date(2026, 12, 20)
    assert due(12, 20, at("2026-12-24T00:00")) is None


def test_catch_up_across_new_year():
    assert due(12, 31, at("2027-01-02T10:00")) == date(2026, 12, 31)


def test_saved_after_it_passed_is_not_announced():
    assert due(12, 20, at("2026-12-21T10:00"), set_at=at("2026-12-21T09:00")) is None


def test_saved_on_the_day_is_announced():
    now = at("2026-12-20T23:55")
    assert due(12, 20, now, set_at=now) == date(2026, 12, 20)


def test_saved_day_is_judged_in_the_users_zone():
    # 20:00 UTC on the 20th is already the 21st in Tokyo.
    saved = at("2026-12-20T20:00")
    assert due(12, 20, saved, "Asia/Tokyo", set_at=saved) is None
