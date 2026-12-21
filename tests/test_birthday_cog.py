import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

from birthdays.store import Birthday
from cogs import birthday as module

GUILD, CHANNEL, USER = 10, 20, 30
LONG_AGO = datetime(2025, 1, 1, tzinfo=UTC)


def utc(text):
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def not_found():
    return discord.NotFound(MagicMock(status=404, reason="Not Found"), "Unknown Member")


def forbidden():
    return discord.Forbidden(MagicMock(status=403, reason="Forbidden"), "Missing Access")


def fake_member(user_id):
    return MagicMock(id=user_id, mention=f"<@{user_id}>", display_name=f"user{user_id}")


def month(value):
    return app_commands.Choice(name="month", value=value)


@pytest.fixture
def world(store):
    world = SimpleNamespace(now=utc("2026-12-20T12:00"), store=store)
    world.channel = MagicMock(id=CHANNEL, mention=f"<#{CHANNEL}>", send=AsyncMock())

    async def fetch_member(user_id):
        return fake_member(user_id)

    world.guild = MagicMock(id=GUILD, unavailable=False)
    world.guild.name = "Test Server"
    world.guild.get_channel.return_value = world.channel
    world.guild.fetch_member = AsyncMock(side_effect=fetch_member)
    world.bot = MagicMock(wait_until_ready=AsyncMock())
    world.bot.get_guild.return_value = world.guild
    world.cog = module.BirthdayCog(world.bot, store, clock=lambda: world.now)

    def interaction():
        i = MagicMock(guild_id=GUILD, guild=world.guild)
        i.user = MagicMock(id=USER, mention=f"<@{USER}>")
        i.response.send_message = AsyncMock()
        i.response.defer = AsyncMock()
        i.response.is_done.return_value = False
        i.followup.send = AsyncMock()
        return i

    async def call(command, *args):
        i = interaction()
        await getattr(world.cog, command).callback(world.cog, i, *args)
        sent = i.response.send_message.call_args or i.followup.send.call_args
        assert sent.kwargs["ephemeral"] is True
        return sent.args[0]

    async def add(m=12, d=20, zone=None, user=USER, set_at=LONG_AGO):
        await store.save(Birthday(GUILD, user, m, d, zone, set_at))

    world.call, world.add, world.interaction = call, add, interaction
    world.posts = lambda: [c.kwargs["content"] for c in world.channel.send.call_args_list]
    return world


@pytest.fixture
async def live(world):
    await world.store.set_channel(GUILD, CHANNEL)
    return world


# /birthday set


async def test_set_follows_the_server_by_default(world):
    await world.store.set_timezone(GUILD, "Asia/Tokyo")
    text = await world.call("set_birthday", month(12), 25)
    assert "December 25" in text and "Asia/Tokyo" in text and "server's default" in text
    assert (await world.store.get(GUILD, USER)).timezone is None


async def test_set_with_override(world):
    text = await world.call("set_birthday", month(12), 25, "america/los angeles")
    assert "your setting" in text
    assert (await world.store.get(GUILD, USER)).timezone == "America/Los_Angeles"


async def test_changing_date_keeps_override(world):
    await world.add(zone="Asia/Seoul")
    await world.call("set_birthday", month(5), 5)
    assert (await world.store.get(GUILD, USER)).timezone == "Asia/Seoul"


@pytest.mark.parametrize("value", ["default", "Server default", " DEFAULT "])
async def test_override_can_be_cleared(world, value):
    await world.add(zone="Asia/Seoul")
    await world.call("set_birthday", month(12), 20, value)
    assert (await world.store.get(GUILD, USER)).timezone is None


async def test_set_rejects_impossible_date(world):
    assert "doesn't have a day 30" in await world.call("set_birthday", month(2), 30)
    assert await world.store.get(GUILD, USER) is None


async def test_set_rejects_unknown_zone_without_changing_anything(world):
    await world.add(zone="Asia/Seoul")
    assert "don't know" in await world.call("set_birthday", month(1), 1, "UTC-8")
    saved = await world.store.get(GUILD, USER)
    assert (saved.month, saved.timezone) == (12, "Asia/Seoul")


async def test_set_explains_leap_day(world):
    assert "February 28" in await world.call("set_birthday", month(2), 29)


async def test_set_warns_when_announcements_are_off(world):
    assert "Announcements are off" in await world.call("set_birthday", month(1), 1)


async def test_set_today_is_announced(live):
    assert "today" in await live.call("set_birthday", month(12), 20)
    await live.cog.check_birthdays()
    assert len(live.posts()) == 1


async def test_set_yesterday_is_not_announced(live):
    await live.call("set_birthday", month(12), 19)
    await live.cog.check_birthdays()
    assert live.posts() == []


async def test_resaving_same_date_keeps_pending_catch_up(live):
    await live.add(12, 19)
    await live.call("set_birthday", month(12), 19, "Europe/London")
    await live.cog.check_birthdays()
    assert "belated" in live.posts()[0]


# /birthday show, remove, upcoming


async def test_show_own_includes_zone(world):
    await world.add(zone="Asia/Seoul")
    assert "Asia/Seoul" in await world.call("show")


async def test_show_other_hides_zone(world):
    await world.add(zone="Asia/Seoul", user=99)
    text = await world.call("show", MagicMock(id=99, mention="<@99>"))
    assert "December 20" in text and "Seoul" not in text


async def test_show_nothing_saved(world):
    assert "haven't saved" in await world.call("show")
    assert "hasn't saved" in await world.call("show", MagicMock(id=99, mention="<@99>"))


async def test_remove(world):
    await world.add()
    assert "Deleted" in await world.call("remove")
    assert "don't have" in await world.call("remove")


async def test_remove_only_affects_the_caller(world):
    await world.add(user=99)
    await world.call("remove")
    assert await world.store.get(GUILD, 99)


async def test_upcoming_order_and_wording(world):
    await world.add(1, 1, user=1)
    await world.add(12, 21, user=2)
    await world.add(12, 20, user=3)
    await world.add(12, 19, user=4)
    lines = (await world.call("upcoming")).splitlines()
    assert [line.split(":")[0] for line in lines] == ["<@3>", "<@2>", "<@1>", "<@4>"]
    assert "today" in lines[0] and "tomorrow" in lines[1] and "in 12 days" in lines[2]


async def test_upcoming_uses_each_users_zone(world):
    world.now = utc("2026-12-20T20:00")  # Already the 21st in Tokyo.
    await world.add(12, 21, "Asia/Tokyo", user=1)
    await world.add(12, 21, user=2)
    lines = (await world.call("upcoming")).splitlines()
    assert "today" in lines[0] and "tomorrow" in lines[1]


async def test_upcoming_skips_departed_members(world):
    await world.add()
    world.guild.fetch_member.side_effect = not_found()
    assert "No birthdays" in await world.call("upcoming")


async def test_upcoming_is_bounded(world):
    for user in range(1, module.UPCOMING_LOOKUPS + 20):
        await world.add(user=user)
    assert len((await world.call("upcoming")).splitlines()) == module.UPCOMING_SHOWN
    assert world.guild.fetch_member.await_count == module.UPCOMING_SHOWN

    world.guild.fetch_member.reset_mock()
    world.guild.fetch_member.side_effect = not_found()
    await world.call("upcoming")
    assert world.guild.fetch_member.await_count == module.UPCOMING_LOOKUPS


# Admin commands


async def test_channel_saved(world):
    world.channel.permissions_for.return_value = discord.Permissions(
        view_channel=True, send_messages=True
    )
    await world.call("set_channel", world.channel)
    assert (await world.store.server(GUILD)).channel_id == CHANNEL


@pytest.mark.parametrize("missing", ["view_channel", "send_messages"])
async def test_channel_rejected_without_permission(world, missing):
    allowed = discord.Permissions(view_channel=True, send_messages=True)
    setattr(allowed, missing, False)
    world.channel.permissions_for.return_value = allowed
    assert "can't post" in await world.call("set_channel", world.channel)
    assert (await world.store.server(GUILD)).channel_id is None


async def test_server_timezone(world):
    await world.call("set_timezone", "asia/tokyo")
    assert (await world.store.server(GUILD)).timezone == "Asia/Tokyo"
    assert "don't know" in await world.call("set_timezone", "nowhere")


@pytest.mark.parametrize("command", ["set_channel", "set_timezone"])
def test_admin_commands_require_manage_server(world, command):
    check = getattr(world.cog, command).checks[0]
    assert check(MagicMock(permissions=discord.Permissions(manage_guild=True)))
    with pytest.raises(app_commands.MissingPermissions):
        check(MagicMock(permissions=discord.Permissions.none()))


async def test_errors_always_answer_the_user(world):
    i = world.interaction()
    await world.cog.cog_app_command_error(i, app_commands.AppCommandError("boom"))
    assert "went wrong" in i.response.send_message.call_args.args[0]

    i = world.interaction()
    i.response.is_done.return_value = True
    await world.cog.cog_app_command_error(i, app_commands.AppCommandError("boom"))
    assert "went wrong" in i.followup.send.call_args.args[0]


# Autocomplete


async def test_user_autocomplete_offers_server_default():
    choices = await module.user_zone_choices(MagicMock(), "")
    assert choices[0].value == "default" and len(choices) <= 25


async def test_autocomplete_is_capped():
    assert len(await module.user_zone_choices(MagicMock(), "e")) == 25
    assert len(await module.server_zone_choices(MagicMock(), "a")) == 25


async def test_server_autocomplete_has_no_default():
    choices = await module.server_zone_choices(MagicMock(), "")
    assert "default" not in [choice.value for choice in choices]


# Announcements


async def test_posts_once(live):
    await live.add()
    for _ in range(5):
        await live.cog.check_birthdays()
    assert live.posts() == [f"🎂 Happy birthday, <@{USER}>!"]


async def test_concurrent_checks_post_once(live):
    await live.add()
    await asyncio.gather(*(live.cog.check_birthdays() for _ in range(10)))
    assert len(live.posts()) == 1


async def test_can_only_ping_the_birthday_user(live):
    await live.add()
    await live.cog.check_birthdays()
    mentions = live.channel.send.call_args.kwargs["allowed_mentions"]
    assert mentions.everyone is False and mentions.roles is False
    assert [user.id for user in mentions.users] == [USER]


async def test_user_zone_beats_server_zone(live):
    await live.store.set_timezone(GUILD, "Asia/Tokyo")
    await live.add(zone="America/Los_Angeles")
    live.now = utc("2026-12-19T15:00")  # Midnight in Tokyo.
    await live.cog.check_birthdays()
    assert live.posts() == []
    live.now = utc("2026-12-20T08:00")  # Midnight in Los Angeles.
    await live.cog.check_birthdays()
    assert len(live.posts()) == 1


async def test_changing_server_zone_moves_followers(live):
    await live.add()
    live.now = utc("2026-12-19T16:00")
    await live.cog.check_birthdays()
    assert live.posts() == []
    await live.store.set_timezone(GUILD, "Asia/Tokyo")
    await live.cog.check_birthdays()
    assert len(live.posts()) == 1


async def test_zone_change_cannot_repeat_a_post(live):
    await live.add(zone="Pacific/Kiritimati")
    await live.cog.check_birthdays()
    await live.add(zone="Etc/GMT+12")
    live.now += timedelta(days=1)
    await live.cog.check_birthdays()
    assert len(live.posts()) == 1


async def test_changing_date_cannot_farm_pings(live):
    await live.call("set_birthday", month(12), 20)
    await live.cog.check_birthdays()
    live.now += timedelta(days=1)
    assert "won't repeat" in await live.call("set_birthday", month(12), 21)
    await live.cog.check_birthdays()
    assert len(live.posts()) == 1


async def test_remove_and_readd_cannot_farm_pings(live):
    await live.call("set_birthday", month(12), 20)
    await live.cog.check_birthdays()
    await live.call("remove")
    await live.call("set_birthday", month(12), 20)
    await live.cog.check_birthdays()
    assert len(live.posts()) == 1


async def test_announced_again_next_year(live):
    await live.add()
    await live.cog.check_birthdays()
    live.now = live.now.replace(year=2027)
    await live.cog.check_birthdays()
    assert len(live.posts()) == 2


async def test_downtime_gets_one_belated_post(live):
    await live.add(12, 18)
    await live.cog.check_birthdays()
    await live.cog.check_birthdays()
    assert live.posts() == [f"🎂 Happy belated birthday, <@{USER}>!"]


async def test_departed_member_is_skipped_but_can_rejoin(live):
    await live.add()
    original = live.guild.fetch_member.side_effect
    live.guild.fetch_member.side_effect = not_found()
    await live.cog.check_birthdays()
    assert live.posts() == []
    live.guild.fetch_member.side_effect = original
    await live.cog.check_birthdays()
    assert len(live.posts()) == 1


@pytest.mark.parametrize("error", [forbidden(), OSError("offline"), TimeoutError()])
async def test_failed_send_is_retried(live, error):
    await live.add()
    live.channel.send.side_effect = error
    await live.cog.check_birthdays()
    live.channel.send.side_effect = None
    await live.cog.check_birthdays()
    await live.cog.check_birthdays()
    assert live.channel.send.await_count == 2  # One failure, then one success.


async def test_one_failure_does_not_block_others(live):
    await live.add(user=1)
    await live.add(user=2)
    live.channel.send.side_effect = [forbidden(), None]
    await live.cog.check_birthdays()
    assert live.channel.send.await_count == 2


@pytest.mark.parametrize("problem", ["no guild", "outage", "no channel"])
async def test_unreachable_server_waits(live, problem):
    await live.add()
    if problem == "no guild":
        live.bot.get_guild.return_value = None
    elif problem == "outage":
        live.guild.unavailable = True
    else:
        live.guild.get_channel.return_value = None
    await live.cog.check_birthdays()
    assert live.posts() == []

    live.bot.get_guild.return_value = live.guild
    live.guild.unavailable = False
    live.guild.get_channel.return_value = live.channel
    await live.cog.check_birthdays()
    assert len(live.posts()) == 1


async def test_database_error_does_not_escape(world, monkeypatch):
    monkeypatch.setattr(world.store, "announceable", AsyncMock(side_effect=OSError("disk")))
    await world.cog.check_safely()


async def test_shutdown_waits_for_a_send_in_progress(live):
    await live.add()
    sending, finish = asyncio.Event(), asyncio.Event()

    async def slow_send(*args, **kwargs):
        sending.set()
        await finish.wait()

    live.channel.send.side_effect = slow_send
    check = asyncio.create_task(live.cog.check_birthdays())
    await asyncio.wait_for(sending.wait(), 5)  # Fail rather than hang.
    unload = asyncio.create_task(live.cog.cog_unload())
    await asyncio.sleep(0.05)
    assert not unload.done()
    finish.set()
    await asyncio.gather(check, unload)


async def test_nothing_is_sent_once_shutdown_starts(live):
    await live.add()
    await live.cog.cog_unload()
    await live.cog.check_birthdays()
    assert live.posts() == []


# The timer itself


def test_timer_runs_every_quarter_hour():
    slots = [t.hour * 60 + t.minute for t in module.BirthdayCog.announcer.time]
    assert slots == list(range(0, 24 * 60, 15))
    assert all(t.tzinfo is UTC for t in module.BirthdayCog.announcer.time)


@pytest.mark.parametrize(
    "now,expected",
    [
        ("2026-12-19T18:14:59", "2026-12-19T18:15"),
        ("2026-12-19T18:15:01", "2026-12-19T18:30"),
        ("2026-12-31T23:50:00", "2027-01-01T00:00"),
    ],
)
def test_timer_next_slot(world, now, expected):
    assert world.cog.announcer._get_next_sleep_time(utc(now)) == utc(expected)


async def test_timer_catches_up_then_survives_errors(world, monkeypatch):
    check = AsyncMock(side_effect=RuntimeError("boom"))
    monkeypatch.setattr(world.cog, "check_birthdays", check)
    start = datetime.now(UTC)
    slots = [(start + timedelta(seconds=s)).timetz() for s in (1, 2)]
    world.cog.announcer.change_interval(time=slots)

    await world.cog.cog_load()
    await asyncio.sleep(0.3)
    assert check.await_count == 1  # The catch-up at startup.
    await asyncio.sleep(2.5)
    assert check.await_count == 3  # Both slots ran despite the errors.
    await world.cog.cog_unload()


# Changes that happen while a check is already running


@pytest.mark.parametrize("change", ["remove", "date", "zone"])
async def test_change_during_a_check_is_respected(live, change):
    await live.add()

    async def user_acts_during_lookup(user_id):
        if change == "remove":
            await live.store.remove(GUILD, user_id)
        elif change == "date":
            await live.add(6, 1)
        else:
            await live.add(zone="Etc/GMT-14")
        return fake_member(user_id)

    live.guild.fetch_member.side_effect = user_acts_during_lookup
    await live.cog.check_birthdays()
    assert live.posts() == []


async def test_channel_change_during_a_check_is_respected(live):
    await live.add()

    async def admin_acts_during_lookup(user_id):
        await live.store.set_channel(GUILD, 999)
        return fake_member(user_id)

    live.guild.fetch_member.side_effect = admin_acts_during_lookup
    await live.cog.check_birthdays()
    assert live.posts() == []


async def test_upcoming_finds_members_behind_many_departed_ones(world):
    for user in range(1, 41):
        await world.add(12, 20, user=user)
    await world.add(12, 25, user=500)

    async def only_500_remains(user_id):
        if user_id != 500:
            raise not_found()

    world.guild.fetch_member.side_effect = only_500_remains
    assert "<@500>" in await world.call("upcoming")


async def test_upcoming_does_not_claim_empty_when_it_stopped_looking(world):
    for user in range(1, module.UPCOMING_LOOKUPS + 2):
        await world.add(user=user)
    world.guild.fetch_member.side_effect = not_found()
    assert "No birthdays saved" not in await world.call("upcoming")
