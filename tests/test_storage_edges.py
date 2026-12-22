"""Data storage across servers, people who leave, damaged rows and the copy command."""

import logging
from unittest.mock import MagicMock

import pytest
import discord

from conftest import put_picture
from cogs import birthday as module
from scripts import zones
from scripts.config import GB, Config
from scripts.store import Birthday, NoBirthday
from test_birthday_cog import GUILD, LONG_AGO, USER, live, not_found, world  # noqa: F401

OTHER_GUILD, THIRD_GUILD = 11, 12
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 992  # 1,000 bytes


def tight(world, bytes_):
    """Make room for exactly this many bytes of pictures."""
    world.cog.config = Config(picture_storage_gb=bytes_ / GB)


def servers(world, **known):
    """Let the bot be in these servers (ID -> name), with some people absent from them."""
    guilds = {}
    for guild_id, name in known.items():
        guild = MagicMock(id=int(guild_id[1:]), unavailable=False)
        guild.name = name
        guild.fetch_member = world.guild.fetch_member
        guilds[guild.id] = guild
    guilds[GUILD] = world.guild
    world.bot.get_guild.side_effect = guilds.get
    return guilds


def leave(world, guild, *users):
    gone = set(users)
    original = world.guild.fetch_member.side_effect

    async def fetch(user_id):
        if user_id in gone:
            raise not_found()
        return await original(user_id)

    guild.fetch_member = world.guild.fetch_member = MagicMock(side_effect=fetch)
    return guild.fetch_member


# A picture belongs to a birthday


async def test_a_picture_is_not_saved_for_a_birthday_that_is_gone(store):
    with pytest.raises(NoBirthday):
        await store.set_picture(1, 2, "birthday.png", PNG)
    assert await store.picture_totals() == (0, 0)
    assert not list(store._pictures.rglob("*.png"))


async def test_removing_during_a_slow_download_leaves_no_picture(world):
    await world.add()
    await world.store.remove(GUILD, USER)  # Happens while the file is downloading.
    assert await world.cog.save_picture(GUILD, USER, "birthday.png", PNG) == "gone"
    assert await world.store.picture_totals() == (0, 0)


async def test_replacing_a_picture_still_works(world):
    await world.add()
    assert await world.cog.save_picture(GUILD, USER, "birthday.png", PNG) == "saved"
    assert await world.cog.save_picture(GUILD, USER, "birthday.png", PNG * 2) == "saved"
    assert await world.store.picture_totals() == (1, 2000)


# Room is made only when it's needed, and only from people who left


async def seeded(world, *people):
    """People in order of when their picture was saved, each with a 1,000 byte picture."""
    for user in people:
        await world.add(user=user)
        await put_picture(world.store, GUILD, user, "birthday.png", PNG)


async def test_nothing_is_deleted_while_there_is_room(world):
    await seeded(world, 1, 2)
    lookups = leave(world, world.guild, 1)
    tight(world, 3000)
    await world.add()
    assert await world.cog.save_picture(GUILD, USER, "birthday.png", PNG) == "saved"
    lookups.assert_not_called()
    assert await world.store.picture_totals() == (3, 3000)


async def test_a_departed_members_picture_makes_room_and_their_birthday_stays(world):
    await seeded(world, 1, 2)
    leave(world, world.guild, 1)
    tight(world, 2000)
    await world.add()
    assert await world.cog.save_picture(GUILD, USER, "birthday.png", PNG) == "saved"
    assert await world.store.get_picture(GUILD, 1) is None
    assert await world.store.get(GUILD, 1) is not None
    assert await world.store.get_picture(GUILD, 2) is not None
    assert await world.store.get_picture(GUILD, USER) is not None


async def test_current_members_pictures_are_never_deleted_for_room(world):
    await seeded(world, 1, 2)
    tight(world, 2000)
    await world.add()
    assert await world.cog.save_picture(GUILD, USER, "birthday.png", PNG) == "full"
    assert await world.store.picture_totals() == (2, 2000)


async def test_the_longest_saved_go_first_and_only_as_many_as_needed(world):
    await seeded(world, 1, 2, 3)
    leave(world, world.guild, 1, 2, 3)
    tight(world, 3000)
    await world.add()
    assert await world.cog.save_picture(GUILD, USER, "birthday.png", PNG) == "saved"
    assert [await world.store.get_picture(GUILD, u) is not None for u in (1, 2, 3)] == [
        False,
        True,
        True,
    ]


async def test_pictures_of_departed_members_are_deleted_only_if_that_is_enough(world):
    await seeded(world, 1, 2, 3)
    leave(world, world.guild, 1)
    tight(world, 3000)
    await world.add()
    # Needs 2,000 bytes freed but only one person left: nothing is worth deleting.
    big = PNG * 2
    assert await world.cog.save_picture(GUILD, USER, "birthday.png", big) == "full"


async def test_a_failed_lookup_is_not_taken_as_leaving(world):
    await seeded(world, 1)
    tight(world, 1000)
    world.guild.fetch_member.side_effect = discord.HTTPException(
        MagicMock(status=500, reason="boom"), "boom"
    )
    await world.add()
    assert await world.cog.save_picture(GUILD, USER, "birthday.png", PNG) == "full"
    assert await world.store.get_picture(GUILD, 1) is not None


async def test_pictures_in_a_server_the_bot_left_make_room(world):
    await world.store.save(Birthday(OTHER_GUILD, 5, 1, 1, None, LONG_AGO))
    await put_picture(world.store, OTHER_GUILD, 5, "birthday.png", PNG)
    servers(world)  # The bot is only in GUILD now.
    tight(world, 1000)
    await world.add()
    assert await world.cog.save_picture(GUILD, USER, "birthday.png", PNG) == "saved"
    assert await world.store.get_picture(OTHER_GUILD, 5) is None


async def test_an_unavailable_server_is_left_alone(world):
    await world.store.save(Birthday(OTHER_GUILD, 5, 1, 1, None, LONG_AGO))
    await put_picture(world.store, OTHER_GUILD, 5, "birthday.png", PNG)
    other = servers(world, s11="Other")[OTHER_GUILD]
    other.unavailable = True
    tight(world, 1000)
    await world.add()
    assert await world.cog.save_picture(GUILD, USER, "birthday.png", PNG) == "full"


# Damaged rows and noisy logs


async def test_upcoming_skips_a_damaged_row_and_lists_the_rest(world, caplog):
    await world.add(m=12, d=25, user=1)
    await world.store._db.execute(
        "INSERT INTO birthdays VALUES (?, 2, 13, 40, NULL, 0)", (GUILD,)
    )
    with caplog.at_level(logging.WARNING):
        text = await world.call("upcoming")
    assert "<@1>" in text and "<@2>" not in text
    await world.call("upcoming")
    assert sum("damaged" in r.message for r in caplog.records) == 1


async def test_an_unknown_stored_zone_is_reported_once(caplog):
    zones._reported.clear()
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            zones.resolve("Mars/Olympus", "UTC")
    assert len([r for r in caplog.records if "Mars/Olympus" in r.message]) == 1


async def test_a_deleted_announcement_channel_is_reported_once(live, caplog):
    await live.add(m=12, d=20)
    live.guild.get_channel.return_value = None
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            await live.cog.check_birthdays()
    assert len([r for r in caplog.records if "no longer exists" in r.message]) == 1


# Copying from another server


async def test_copy_brings_the_birthday_and_the_zone_they_celebrate_in(world):
    servers(world, s11="Other Server")
    await world.store.set_timezone(OTHER_GUILD, "Asia/Tokyo")
    await world.store.save(Birthday(OTHER_GUILD, USER, 3, 9, None, LONG_AGO))
    text = await world.call("copy", str(OTHER_GUILD))
    assert "Other Server" in text
    saved = await world.store.get(GUILD, USER)
    assert (saved.month, saved.day) == (3, 9)
    assert saved.timezone == "Asia/Tokyo"  # This server's default is UTC.


async def test_copy_follows_the_server_when_the_zones_agree(world):
    servers(world, s11="Other Server")
    await world.store.save(Birthday(OTHER_GUILD, USER, 3, 9, None, LONG_AGO))
    await world.call("copy", str(OTHER_GUILD))
    assert (await world.store.get(GUILD, USER)).timezone is None


async def test_copy_leaves_the_source_alone(world):
    servers(world, s11="Other Server")
    original = Birthday(OTHER_GUILD, USER, 3, 9, "Asia/Tokyo", LONG_AGO)
    await world.store.save(original)
    await world.call("copy", str(OTHER_GUILD))
    assert await world.store.get(OTHER_GUILD, USER) == original


async def test_nothing_is_copied_from_a_server_the_person_is_not_in(world):
    servers(world, s11="Secret Server")
    await world.store.save(Birthday(OTHER_GUILD, USER, 3, 9, None, LONG_AGO))
    leave(world, world.bot.get_guild(OTHER_GUILD), USER)
    text = await world.call("copy", str(OTHER_GUILD))
    assert await world.store.get(GUILD, USER) is None
    assert "Secret Server" not in text


async def test_the_answer_is_the_same_for_a_server_that_does_not_exist(world):
    servers(world, s11="Secret Server")
    await world.store.save(Birthday(OTHER_GUILD, USER, 3, 9, None, LONG_AGO))
    leave(world, world.bot.get_guild(OTHER_GUILD), USER)
    refused = await world.call("copy", str(OTHER_GUILD))
    assert await world.call("copy", "999999999999999999") == refused
    assert await world.call("copy", "not a number") == refused
    assert await world.call("copy", "") == refused


async def test_being_an_admin_gives_no_way_in(world):
    servers(world, s11="Secret Server")
    await world.store.save(Birthday(OTHER_GUILD, 77, 3, 9, None, LONG_AGO))  # Someone else's.
    i = world.interaction()
    i.permissions = MagicMock(manage_guild=True, administrator=True)
    await world.cog.copy.callback(world.cog, i, str(OTHER_GUILD))
    assert await world.store.get(GUILD, USER) is None
    assert await world.store.get(GUILD, 77) is None


async def test_copy_needs_a_birthday_in_the_source(world):
    servers(world, s11="Other Server")
    text = await world.call("copy", str(OTHER_GUILD))
    assert "saved a birthday" in text and await world.store.get(GUILD, USER) is None


async def test_copy_from_this_server_is_refused(world):
    await world.add()
    assert "this server" in (await world.call("copy", str(GUILD))).lower()


async def test_copy_never_copies_anyone_elses_birthday(world):
    servers(world, s11="Other Server")
    await world.store.save(Birthday(OTHER_GUILD, 77, 3, 9, None, LONG_AGO))
    await world.call("copy", str(OTHER_GUILD))
    assert await world.store.get(GUILD, USER) is None


async def test_copy_replaces_a_birthday_already_saved_here(world):
    servers(world, s11="Other Server")
    await world.add(m=1, d=1)
    await world.store.save(Birthday(OTHER_GUILD, USER, 3, 9, None, LONG_AGO))
    await world.call("copy", str(OTHER_GUILD))
    saved = await world.store.get(GUILD, USER)
    assert (saved.month, saved.day) == (3, 9)


async def test_copy_brings_the_picture_where_pictures_are_on(world):
    servers(world, s11="Other Server")
    await world.store.set_embed(GUILD, None, True)
    await world.store.save(Birthday(OTHER_GUILD, USER, 3, 9, None, LONG_AGO))
    await put_picture(world.store, OTHER_GUILD, USER, "birthday.png", PNG)
    text = await world.call("copy", str(OTHER_GUILD))
    assert "picture" in text
    assert (await world.store.get_picture(GUILD, USER))[1] == PNG
    assert await world.store.get_picture(OTHER_GUILD, USER) is not None


async def test_copy_skips_the_picture_where_pictures_are_off(world):
    servers(world, s11="Other Server")
    await world.store.save(Birthday(OTHER_GUILD, USER, 3, 9, None, LONG_AGO))
    await put_picture(world.store, OTHER_GUILD, USER, "birthday.png", PNG)
    text = await world.call("copy", str(OTHER_GUILD))
    assert "wasn't copied" in text
    assert await world.store.get_picture(GUILD, USER) is None
    assert await world.store.get(GUILD, USER) is not None


async def test_copy_says_so_when_the_picture_does_not_fit(world):
    servers(world, s11="Other Server")
    await world.store.set_embed(GUILD, None, True)
    await world.store.save(Birthday(OTHER_GUILD, USER, 3, 9, None, LONG_AGO))
    await put_picture(world.store, OTHER_GUILD, USER, "birthday.png", PNG)
    tight(world, 1000)  # The copy in the source already fills it.
    text = await world.call("copy", str(OTHER_GUILD))
    assert "storage space" in text
    assert await world.store.get(GUILD, USER) is not None


async def test_the_list_offers_only_servers_the_person_is_in(world):
    servers(world, s11="Alpha", s12="Beta", s13="Hidden")
    for guild in (OTHER_GUILD, THIRD_GUILD, 13):
        await world.store.save(Birthday(guild, USER, 3, 9, None, LONG_AGO))
    await world.store.save(Birthday(GUILD, USER, 3, 9, None, LONG_AGO))
    leave(world, world.bot.get_guild(13), USER)

    i = world.interaction()
    choices = await world.cog.source_choices(i, "")
    assert {c.name for c in choices} == {"Alpha", "Beta"}
    assert {c.value for c in choices} == {str(OTHER_GUILD), str(THIRD_GUILD)}


async def test_the_list_can_be_searched(world):
    servers(world, s11="Alpha", s12="Beta")
    for guild in (OTHER_GUILD, THIRD_GUILD):
        await world.store.save(Birthday(guild, USER, 3, 9, None, LONG_AGO))
    choices = await world.cog.source_choices(world.interaction(), "bet")
    assert [c.name for c in choices] == ["Beta"]
