import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import discord
import pytest

import guilds
from scripts.role_manager import RoleManager
from scripts.store import Birthday, RoleGrant

GUILD, USER = 4004, 30
LONG_AGO = datetime(2025, 1, 1, tzinfo=UTC)
PARTY = guilds.PARTY


def utc(text):
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def http_error(kind, status):
    return kind(MagicMock(status=status, reason="error"), "error")


@pytest.fixture
async def world(store):
    w = SimpleNamespace(store=store, now=utc("2026-12-20T12:00"), closing=False)
    w.guild = guilds.make_guild()
    w.has = {}  # user -> role IDs they have in "Discord"
    w.calls = []
    w.add_error = w.remove_error = w.during_lookup = None
    w.left = set()

    async def fetch_member(user_id):
        if user_id in w.left:
            raise http_error(discord.NotFound, 404)
        if w.during_lookup:
            await w.during_lookup()
        roles = w.has.setdefault(user_id, set())

        async def add_roles(role, reason):
            if w.add_error:
                raise w.add_error
            roles.add(role.id)
            w.calls.append(("add", user_id, role.id))

        async def remove_roles(role, reason):
            if w.remove_error:
                raise w.remove_error
            roles.discard(role.id)
            w.calls.append(("remove", user_id, role.id))

        return MagicMock(
            id=user_id,
            roles=[SimpleNamespace(id=role_id) for role_id in roles],
            add_roles=add_roles,
            remove_roles=remove_roles,
        )

    def use(guild):
        w.guild = SimpleNamespace(
            id=guild.id,
            unavailable=False,
            get_role=guild.get_role,
            fetch_member=fetch_member,
        )
        w.bot.get_guild.return_value = w.guild

    async def check(when=None):
        if when:
            w.now = utc(when)
        await w.manager.check(w.now)

    async def born(m=12, d=20, zone=None, user=USER, set_at=LONG_AGO):
        await store.save(Birthday(GUILD, user, m, d, zone, set_at))

    w.bot = MagicMock()
    use(w.guild)
    w.manager = RoleManager(w.bot, store, asyncio.Lock(), lambda: w.closing)
    w.use, w.check, w.born = use, check, born
    w.holds = lambda user=USER, role=PARTY: role in w.has.get(user, set())
    await store.set_role(GUILD, PARTY)
    return w


# The normal day


async def test_given_at_midnight_and_removed_at_the_next(world):
    await world.born()
    await world.check("2026-12-19T23:45")
    assert not world.holds()
    await world.check("2026-12-20T00:00")
    assert world.holds()
    await world.check("2026-12-20T23:45")
    assert world.holds()
    await world.check("2026-12-21T00:00")
    assert not world.holds()
    assert await world.store.held_roles() == {}


@pytest.mark.parametrize(
    "zone,month,day,start,end",
    [
        ("Asia/Tokyo", 12, 20, "2026-12-19T15:00", "2026-12-20T15:00"),
        ("Asia/Kathmandu", 12, 20, "2026-12-19T18:15", "2026-12-20T18:15"),
        ("America/Los_Angeles", 3, 14, "2027-03-14T08:00", "2027-03-15T07:00"),  # 23 hours
        ("America/Los_Angeles", 11, 7, "2027-11-07T07:00", "2027-11-08T08:00"),  # 25 hours
        ("America/Santiago", 9, 5, "2026-09-05T04:00", "2026-09-06T04:00"),  # No midnight
        ("UTC", 2, 29, "2027-02-28T00:00", "2027-03-01T00:00"),
        ("UTC", 2, 29, "2028-02-29T00:00", "2028-03-01T00:00"),
        ("UTC", 12, 31, "2026-12-31T00:00", "2027-01-01T00:00"),
    ],
)
async def test_exact_boundaries(world, zone, month, day, start, end):
    await world.born(month, day, zone)
    start, end = utc(start), utc(end)
    for when, expected in [
        (start - timedelta(minutes=15), False),
        (start, True),
        (end - timedelta(minutes=15), True),
        (end, False),
    ]:
        world.now = when
        await world.check()
        assert world.holds() is expected, when


async def test_checks_are_idempotent(world):
    await world.born()
    for _ in range(5):
        await world.check()
    assert world.calls == [("add", USER, PARTY)]


async def test_follows_the_servers_zone(world):
    await world.store.set_timezone(GUILD, "Asia/Tokyo")
    await world.born()
    await world.check("2026-12-19T15:00")
    assert world.holds()


async def test_no_belated_role(world):
    await world.born(12, 19)
    await world.check()
    assert not world.holds()


async def test_saved_after_it_passed_gets_nothing(world):
    await world.born(12, 19, set_at=world.now)
    await world.check()
    assert not world.holds()


async def test_works_without_an_announcement_channel(world):
    await world.born()
    assert (await world.store.server(GUILD)).channel_id is None
    await world.check()
    assert world.holds()


async def test_again_next_year(world):
    await world.born()
    await world.check("2026-12-20T12:00")
    await world.check("2026-12-21T12:00")
    await world.check("2027-12-20T12:00")
    assert world.holds()


# Abuse


async def test_changing_date_cannot_farm_the_role(world):
    await world.born()
    await world.check()
    await world.born(12, 21)
    await world.check("2026-12-21T12:00")
    assert not world.holds()


async def test_changing_date_ends_it_early(world):
    await world.born()
    await world.check()
    await world.born(6, 1)
    await world.check()
    assert not world.holds()


async def test_removing_birthday_ends_it_and_readding_does_not_restore_it(world):
    await world.born()
    await world.check()
    await world.store.remove(GUILD, USER)
    await world.check()
    assert not world.holds()
    await world.born()
    await world.check()
    assert not world.holds()


async def test_changing_zone_cannot_stretch_the_day(world):
    await world.born(zone="Pacific/Kiritimati")  # Its day ends at 10:00 UTC on the 20th.
    await world.check("2026-12-20T09:00")
    assert world.holds()
    await world.born(zone="Etc/GMT+12")
    await world.check("2026-12-20T10:00")
    assert not world.holds()
    await world.check("2026-12-20T13:00")  # The 20th has begun in the new zone.
    assert not world.holds()


async def test_moderator_removal_is_respected(world):
    await world.born()
    await world.check()
    world.has[USER].clear()
    await world.check()
    assert not world.holds()


async def test_role_given_by_a_person_is_never_removed(world):
    world.has[USER] = {PARTY}
    await world.born()
    await world.check()
    await world.check("2026-12-21T00:00")
    assert world.holds()
    assert world.calls == []


async def test_dangerous_role_is_never_given(world):
    world.use(guilds.make_guild(party=guilds.perms(administrator=True)))
    await world.born()
    await world.check()
    assert world.calls == []


async def test_role_that_becomes_dangerous_is_taken_back(world):
    await world.born()
    await world.check()
    world.use(guilds.make_guild(party=guilds.perms(ban_members=True)))
    await world.check()
    assert not world.holds()


async def test_channel_permission_added_later_takes_it_back(world):
    await world.born()
    await world.check()
    world.use(guilds.make_guild(overwrites=[(PARTY, {"manage_messages": True})]))
    await world.check()
    assert not world.holds()


async def test_role_becoming_dangerous_during_lookup(world):
    await world.born()
    role = world.guild.get_role(PARTY)

    async def edited():
        role._permissions = discord.Permissions(administrator=True).value

    world.during_lookup = edited
    await world.check()
    assert world.calls == []


# Settings changes


async def test_turning_off_takes_it_back(world):
    await world.born()
    await world.check()
    await world.store.set_role(GUILD, None)
    await world.check()
    assert not world.holds()


async def test_turning_back_on_the_same_day_restores_it(world):
    await world.born()
    await world.check()
    await world.store.set_role(GUILD, None)
    await world.check()
    await world.store.set_role(GUILD, PARTY)
    await world.check()
    assert world.holds()


async def test_switching_to_a_missing_role(world):
    await world.born()
    await world.check()
    await world.store.set_role(GUILD, guilds.ADMIN + 100)  # A role that doesn't exist.
    await world.check()
    assert not world.holds()


async def test_switching_roles_swaps_them(world):
    await world.born()
    await world.check()
    await world.store.set_role(GUILD, guilds.SECOND)
    await world.check()
    assert not world.holds()
    assert world.holds(role=guilds.SECOND)
    await world.check("2026-12-21T00:00")
    assert not world.holds(role=guilds.SECOND)


async def test_chosen_mid_day(world):
    await world.store.set_role(GUILD, None)
    await world.born()
    await world.check("2026-12-20T09:00")
    await world.store.set_role(GUILD, PARTY)
    await world.check("2026-12-20T15:00")
    assert world.holds()


@pytest.mark.parametrize("change", ["remove", "role off"])
async def test_change_during_lookup_is_respected(world, change):
    await world.born()

    async def changed():
        if change == "remove":
            await world.store.remove(GUILD, USER)
        else:
            await world.store.set_role(GUILD, None)

    world.during_lookup = changed
    await world.check()
    assert world.calls == []


async def test_revoke_rechecks_after_lookup(world):
    await world.born()
    await world.check()
    await world.store.set_role(GUILD, None)

    async def turned_back_on():
        await world.store.set_role(GUILD, PARTY)

    world.during_lookup = turned_back_on
    await world.check()
    assert world.holds()


# Failures


async def test_offline_at_midnight_still_takes_it_back(world):
    await world.born()
    await world.check()
    await world.check("2027-01-15T07:00")
    assert not world.holds()


@pytest.mark.parametrize(
    "error", [http_error(discord.Forbidden, 403), OSError("offline"), TimeoutError()]
)
async def test_failed_add_is_retried(world, error):
    await world.born()
    world.add_error = error
    await world.check()
    assert not world.holds()
    world.add_error = None
    await world.check()
    assert world.holds()
    await world.check("2026-12-21T00:00")
    assert not world.holds()


async def test_refused_add_leaves_no_record(world):
    await world.born()
    world.add_error = http_error(discord.Forbidden, 403)
    await world.check()
    assert await world.store.held_roles() == {}


async def test_uncertain_add_keeps_a_record(world):
    await world.born()
    world.add_error = TimeoutError()
    await world.check()
    assert await world.store.held_roles() == {RoleGrant(GUILD, USER, PARTY): False}


async def test_crash_after_add_before_confirming(world):
    await world.born()
    await world.store.record_role(RoleGrant(GUILD, USER, PARTY), confirmed=False)
    world.has[USER] = {PARTY}
    await world.check()
    assert await world.store.held_roles() == {RoleGrant(GUILD, USER, PARTY): True}
    await world.check("2026-12-21T00:00")
    assert not world.holds()


@pytest.mark.parametrize(
    "error", [http_error(discord.Forbidden, 403), OSError("offline"), TimeoutError()]
)
async def test_failed_removal_is_retried(world, error):
    await world.born()
    await world.check()
    world.remove_error = error
    await world.check("2026-12-21T00:00")
    assert world.holds()
    world.remove_error = None
    await world.check("2026-12-25T00:00")
    assert not world.holds()


async def test_removal_of_vanished_member_is_forgotten(world):
    await world.born()
    await world.check()
    world.remove_error = http_error(discord.NotFound, 404)
    await world.check("2026-12-21T00:00")
    assert await world.store.held_roles() == {}


async def test_member_who_left(world):
    await world.born()
    await world.check()
    world.left.add(USER)
    await world.check("2026-12-21T00:00")
    assert await world.store.held_roles() == {}


async def test_absent_member_gets_nothing(world):
    await world.born()
    world.left.add(USER)
    await world.check()
    assert world.calls == []


async def test_deleted_role_is_forgotten(world):
    await world.born()
    await world.check()
    world.guild.get_role = lambda role_id: None
    await world.check()
    assert await world.store.held_roles() == {}


async def test_outage_does_not_lose_records(world):
    await world.born()
    await world.check()
    world.guild.unavailable = True
    world.guild.get_role = lambda role_id: None  # What an outage looks like.
    await world.check("2026-12-21T00:00")
    assert await world.store.held_roles()


async def test_one_failure_does_not_block_others(world):
    await world.born(user=1)
    await world.born(user=2)
    failed = []

    async def first_fails():
        if not failed:
            failed.append(True)
            raise OSError("offline")

    world.during_lookup = first_fails
    await world.check()
    assert world.holds(1) != world.holds(2)


async def test_unmanageable_role_waits(world):
    world.use(guilds.make_guild(party_position=15))
    await world.born()
    await world.check()
    assert world.calls == []
    world.use(guilds.make_guild())
    await world.check()
    assert world.holds()


async def test_nothing_changes_once_shutdown_starts(world):
    await world.born()
    world.closing = True
    await world.check()
    assert world.calls == []


async def test_no_removal_once_shutdown_starts(world):
    await world.born()
    await world.check()
    world.closing = True
    await world.check("2026-12-21T00:00")
    assert world.holds()


# Privacy


async def test_dates_are_blanked_after_the_day(world):
    await world.born()
    await world.check()
    await world.check("2026-12-21T00:00")
    async with world.store._db.execute("SELECT month, day, ends_at FROM birthday_days") as c:
        assert await c.fetchall() == [(None, None, 0)]


async def test_remove_blanks_the_date(world):
    await world.born()
    await world.check()
    await world.store.remove(GUILD, USER)
    async with world.store._db.execute("SELECT month, day, ends_at FROM birthday_days") as c:
        assert await c.fetchall() == [(None, None, 0)]


async def test_changing_the_birthday_takes_the_role_back_and_gives_no_second_day(world):
    await world.born(12, 20)
    await world.check("2026-12-20T09:00")
    assert world.holds()
    await world.store.save(Birthday(GUILD, USER, 12, 22, None, LONG_AGO))
    await world.check("2026-12-20T09:15")
    assert not world.holds()  # Taken back at the next check.
    await world.check("2026-12-22T09:00")
    assert not world.holds()  # The new date brings nothing: one role day a year.
    await world.check("2027-12-22T09:00")
    assert world.holds()  # Next year it works as usual.
