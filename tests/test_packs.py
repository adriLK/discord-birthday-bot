"""Birthday packs: the files, turning them on, announcing them and listing them."""

import logging
from datetime import date
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import bot
from cogs.packs import PacksCog
from scripts import packs, posts
from test_birthday_cog import CHANNEL, GUILD, USER, forbidden, utc, world  # noqa: F401

HEADER = "# name: Test Pack\n# description: For tests\nid,name,month,day,image_url\n"
URL = "https://example.com/polk.png"


def make(pack_id="presidents", name="Presidents", entries=None):
    entries = entries or [
        packs.Entry("polk", "James K. Polk", 12, 20, URL),
        packs.Entry("harding", "Warren G. Harding", 12, 20),
        packs.Entry("lincoln", "Abraham Lincoln", 2, 12),
    ]
    return packs.make(pack_id, name, "", entries)


@pytest.fixture
async def on(world):
    """A server with a channel and one pack on since before today."""
    pack = make()
    world.cog.packs[pack.id] = pack
    await world.store.set_channel(GUILD, CHANNEL)
    await world.store.enable_pack(GUILD, pack.id, utc("2026-12-01T00:00"))
    return world


def sent(world):
    return [c.kwargs for c in world.channel.send.call_args_list]


# The line under the birthday


def line(entry, day=date(2026, 12, 20), message=None):
    return posts.pack_message(make(entries=[entry]) if not message else packs.make(
        "p", "P", "", [entry], message), entry, day)


@pytest.mark.parametrize(
    "pronoun, start",
    [("he", "He was"), ("she", "She was"), ("they", "They were"), (None, "They were"), ("it", "It was")],
)
def test_the_default_line_uses_the_pronoun(pronoun, start):
    entry = packs.Entry("a", "A", 12, 20, year=1800, pronoun=pronoun)
    assert line(entry) == f"{start} born 226 years ago, in 1800."


def test_one_year_is_singular():
    entry = packs.Entry("a", "A", 1, 1, year=2025, pronoun="she")
    assert line(entry, date(2026, 1, 1)) == "She was born 1 year ago, in 2025."


def test_no_line_about_the_year_without_one_or_before_birth():
    assert line(packs.Entry("a", "A", 1, 1), date(2026, 1, 1)) is None
    assert line(packs.Entry("a", "A", 1, 1, year=2026), date(2026, 1, 1)) is None


def test_a_packs_own_message():
    entry = packs.Entry("a", "A_b", 12, 20, year=1995)
    message = "The IRL racehorse was born {Years} ago, in {year}."
    assert line(entry, message=message) == "The IRL racehorse was born 31 years ago, in 1995."
    assert line(packs.Entry("a", "A_b", 12, 20), message="Cheers {name}!") == "Cheers A_b!".replace("_", "\\_")


@pytest.mark.parametrize("header", [
    "# message: Born {years} ago, in {year}.",
    '"# message: Born {years} ago, in {year}.",,,,',
])
def test_the_message_is_read_from_the_csv_and_saved(tmp_path, header):
    source = tmp_path / "test.csv"
    source.write_text(f"# name: T\n{header}\nid,name,month,day,image_url\na,Ann,1,1,\n", encoding="utf-8")
    pack = packs.read(source)
    assert pack.message == "Born {years} ago, in {year}."


@pytest.mark.parametrize("message", ["{age} today", "x" * 201])
def test_a_bad_message_is_refused(message):
    with pytest.raises(packs.PackError):
        packs.make("p", "P", "", [packs.Entry("a", "A", 1, 1)], message)


async def test_ten_long_cards_fit_in_one_message(on):
    entries = [packs.Entry(f"p{n}", "N" * 80, 12, 20) for n in range(10)]
    on.cog.packs["presidents"] = packs.make("presidents", "P" * 50, "", entries, "{name} " * 28)
    await on.cog.check_packs()
    assert sum(len(e) for e in sent(on)[0]["embeds"]) <= 6000


@pytest.mark.parametrize("late", [False, True])
async def test_cards_give_the_age(on, late):
    entry = packs.Entry("a", "Ann", 12, 20, year=1800, pronoun="she")
    on.cog.packs["presidents"] = make(entries=[entry])
    if late:
        on.now = utc("2026-12-21T12:00")
    await on.cog.check_packs()
    first = "December 20 was" if late else "Today, December 20, is"
    assert sent(on)[0]["embeds"][0].description == (
        f"{first} Ann's birthday! 🎂\nShe was born 226 years ago, in 1800."
    )


def test_year_and_pronoun_columns_are_read_and_saved(tmp_path):
    source = tmp_path / "test.csv"
    source.write_text(
        "# name: T\npronoun,id,name,month,day,year,image_url\nShe,a,Ann,2,29,1996,\n,b,Bo,1,1,,\n",
        encoding="utf-8",
    )
    pack = packs.read(source)
    assert [(e.year, e.pronoun) for e in pack.entries] == [(1996, "she"), (None, None)]


@pytest.mark.parametrize(
    "row", ["a,Ann,1,1,,x,", "a,Ann,1,1,,0,", "a,Ann,1,1,,-5,", "a,Ann,2,29,,1900,", "a,Ann,1,1,,,her"]
)
def test_a_bad_year_or_pronoun_is_refused(tmp_path, row):
    source = tmp_path / "test.csv"
    source.write_text(f"# name: T\nid,name,month,day,image_url,year,pronoun\n{row}\n", encoding="utf-8")
    with pytest.raises(packs.PackError):
        packs.read(source)


# The files


def test_a_csv_file_is_a_pack(tmp_path):
    source = tmp_path / "test.csv"
    source.write_text(HEADER + f'a,"Doe, Jane",2,29,{URL}\nb,Bo,1,1,\n', encoding="utf-8-sig")
    pack = packs.load_folder(tmp_path)["test"]
    assert (pack.name, pack.description) == ("Test Pack", "For tests")
    assert pack.entries == (packs.Entry("a", "Doe, Jane", 2, 29, URL), packs.Entry("b", "Bo", 1, 1))


@pytest.mark.parametrize(
    "rows",
    [
        "a,Ann,4,31,\n",
        "a,Ann,x,1,\n",
        "a,Ann,1,1,\na,Bo,1,2,\n",
        "Not An Id,Ann,1,1,\n",
        "a,,1,1,\n",
        "a,Ann,1,1,http://example.com/a.png\n",
        "a,Ann,1,1,https://exa mple.com/a.png\n",
        "a,Ann,1,1,file:///c:/secret\n",
        "a,Ann\n",
        "",
    ],
)
def test_a_bad_csv_is_refused(tmp_path, rows):
    source = tmp_path / "test.csv"
    source.write_text(HEADER + rows, encoding="utf-8")
    with pytest.raises(packs.PackError):
        packs.read(source)


@pytest.mark.parametrize("name", packs.RESERVED)
def test_reserved_pack_names_are_refused(name):
    with pytest.raises(packs.PackError):
        make(name)


def test_a_broken_file_is_skipped_and_the_rest_load(tmp_path, caplog):
    (tmp_path / "good.csv").write_text(HEADER + "a,Ann,1,1,\n", encoding="utf-8")
    (tmp_path / "bad.csv").write_bytes(b"\xff\xfe\x00 not text")
    with caplog.at_level(logging.WARNING):
        assert list(packs.load_folder(tmp_path)) == ["good"]
    assert "bad.csv" in caplog.text


def test_a_missing_folder_means_no_packs(tmp_path):
    assert packs.load_folder(tmp_path / "nothing") == {}


def test_the_packs_that_come_with_the_bot_load():
    found = packs.load_folder(bot.PACKS_PATH)
    assert {name: len(pack.entries) for name, pack in found.items()} == {
        "umamusume": 136,
        "us-presidents": 45,
    }


# Announcements


async def test_same_day_birthdays_share_one_post(on):
    await on.cog.check_packs()
    [post] = sent(on)
    assert "content" not in post
    assert [e.description for e in post["embeds"]] == [
        "Today, December 20, is James K. Polk's birthday! 🎂",
        "Today, December 20, is Warren G. Harding's birthday! 🎂",
    ]
    assert [e.image.url for e in post["embeds"]] == [URL, None]
    assert [e.thumbnail.url for e in post["embeds"]] == [None, None]
    assert post["embeds"][0].footer.text == "Presidents"
    assert not post["allowed_mentions"].users
    await on.cog.check_packs()
    assert len(sent(on)) == 1


async def test_more_than_ten_are_split(on):
    on.cog.packs["presidents"] = make(
        entries=[packs.Entry(f"p{n:02}", f"P{n:02}", 12, 20) for n in range(23)]
    )
    await on.cog.check_packs()
    assert [len(p["embeds"]) for p in sent(on)] == [10, 10, 3]


async def test_late_posts_say_so(on):
    on.now = utc("2026-12-22T12:00")
    await on.cog.check_packs()
    text = sent(on)[0]["embeds"][0].description
    assert text == "December 20 was James K. Polk's birthday! 🎂"


async def test_turning_a_pack_on_skips_days_already_past(on):
    await on.store.disable_pack(GUILD, "presidents")
    await on.store.enable_pack(GUILD, "presidents", utc("2026-12-21T00:00"))
    on.now = utc("2026-12-21T12:00")
    await on.cog.check_packs()
    assert sent(on) == []


async def test_turning_a_pack_off_and_on_does_not_repeat(on):
    await on.cog.check_packs()
    await on.store.disable_pack(GUILD, "presidents")
    await on.store.enable_pack(GUILD, "presidents", on.now)
    await on.cog.check_packs()
    assert len(sent(on)) == 1


async def test_without_embed_links_it_is_plain_text(on):
    on.channel.permissions_for.return_value = discord.Permissions.none()
    await on.cog.check_packs()
    [post] = sent(on)
    assert "embeds" not in post
    assert "is James K. Polk's birthday!" in post["content"]


async def test_a_failed_send_is_retried(on):
    on.channel.send.side_effect = [forbidden(), None]
    await on.cog.check_safely()
    await on.cog.check_packs()
    assert len(sent(on)) == 2 and len(sent(on)[1]["embeds"]) == 2


async def test_a_missing_pack_file_is_reported_once(on, caplog):
    on.cog.packs.clear()
    await on.cog.check_packs()
    await on.cog.check_packs()
    assert sent(on) == [] and caplog.text.count("isn't in the packs folder") == 1


async def test_packs_use_the_servers_default_message(on):
    await on.store.set_default_messages(GUILD, "Cheers {user} of {server}, {date}!", None)
    await on.store.set_messages(GUILD, "Members only", None)
    await on.cog.check_packs()
    [post] = sent(on)
    assert post["embeds"][0].description == "Cheers James K. Polk of Test Server, December 20!"
    assert "content" not in post


# /birthday upcoming


async def test_upcoming_filters(on):
    await on.add(12, 21)
    users = await on.call("upcoming")
    assert f"<@{USER}>" in users and "Polk" not in users
    assert await on.call("upcoming", "users") == users
    pack = await on.call("upcoming", "presidents")
    assert "Polk" in pack and f"<@{USER}>" not in pack and "(Presidents)" not in pack
    lines = (await on.call("upcoming", "all")).splitlines()
    assert [line.split(":")[0] for line in lines] == [
        "James K. Polk (Presidents)",
        "Warren G. Harding (Presidents)",
        f"<@{USER}>",
        "Abraham Lincoln (Presidents)",
    ]


@pytest.mark.parametrize("choice", ["villains", "nonsense"])
async def test_upcoming_refuses_packs_that_are_not_on_here(on, choice):
    on.cog.packs["villains"] = make("villains", "Villains")  # Loaded, but off.
    assert "from the list" in await on.call("upcoming", choice)


async def test_upcoming_ignores_packs_on_in_another_server(on):
    on.cog.packs["villains"] = make("villains", "Villains")
    await on.store.enable_pack(GUILD + 1, "villains", on.now)
    assert "from the list" in await on.call("upcoming", "villains")
    assert "Villains" not in await on.call("upcoming", "all")


async def test_upcoming_suggests_only_enabled_packs(on):
    on.cog.packs["villains"] = make("villains", "Villains")
    choices = await on.cog.show_choices(on.interaction(), "")
    assert [c.value for c in choices] == ["users", "all", "presidents"]


# /packs


@pytest.fixture
def admin(world):
    world.cog.packs["presidents"] = make()
    cog = PacksCog(world.bot, world.store, world.cog.packs)

    async def call(command, *args, allowed=True):
        i = world.interaction()
        i.permissions = discord.Permissions(manage_guild=allowed)
        await getattr(cog, command).callback(cog, i, *args)
        assert i.response.send_message.call_args.kwargs["ephemeral"] is True
        return i.response.send_message.call_args.args[0]

    return call


async def preview(world, *args):
    cog = PacksCog(world.bot, world.store, world.cog.packs, clock=lambda: world.now)
    i = world.interaction()
    await cog.preview.callback(cog, i, *args)
    assert i.response.send_message.call_args.kwargs["ephemeral"] is True
    notes = i.followup.send.call_args.args[0] if i.followup.send.called else ""
    return i.response.send_message.call_args, notes


async def test_preview_shows_a_random_entry_and_records_nothing(on, monkeypatch):
    monkeypatch.setattr("random.choice", lambda entries: entries[-1])
    post, notes = await preview(on, "presidents")
    [card] = post.kwargs["embeds"]
    assert "Abraham Lincoln's birthday! 🎂" in card.description
    assert "February 12" in card.description
    assert "Nothing was recorded" in notes
    await on.cog.check_packs()
    assert len(sent(on)) == 1  # The real post still goes out.


async def test_preview_can_show_the_next_birthday(on):
    on.now = utc("2027-01-05T12:00")  # Past December 20, so Lincoln is next.
    post, notes = await preview(on, "presidents", "next")
    [card] = post.kwargs["embeds"]
    assert "Abraham Lincoln" in card.description
    assert "on February 12" in notes
    assert not await on.store.was_pack_announced(GUILD, "presidents", "lincoln", 2027)


async def test_the_next_birthday_includes_everyone_on_that_day(on):
    on.now = utc("2026-12-20T12:00")
    post, notes = await preview(on, "presidents", "next")
    assert len(post.kwargs["embeds"]) == 2
    assert "today" in notes


async def test_preview_pages_go_through_everyone(world):
    world.cog.packs["presidents"] = make(
        entries=[packs.Entry(f"p{n:02}", f"P{n:02}", 3, n + 1, URL if n else None) for n in range(12)]
    )
    first, notes = await preview(world, "presidents", "random", 1)
    assert first.kwargs["content"] == "Presidents, page 1 of 2"
    assert len(first.kwargs["embeds"]) == 10
    assert first.kwargs["embeds"][0].description == "March 1"
    assert "1 on this page have no picture link" in notes
    second, _ = await preview(world, "presidents", "random", 2)
    assert [e.title for e in second.kwargs["embeds"]] == ["P10", "P11"]
    past, _ = await preview(world, "presidents", "random", 3)
    assert "only has 2" in past.args[0]


async def test_preview_needs_a_real_pack(world):
    post, _ = await preview(world, "nonsense")
    assert "no pack" in post.args[0]


def test_preview_is_for_admins():
    [check] = PacksCog.preview.checks
    member = MagicMock(permissions=discord.Permissions.none())
    with pytest.raises(discord.app_commands.MissingPermissions):
        check(member)


async def test_only_admins_change_packs(world, admin):
    assert "Manage Server" in await admin("enable", "presidents", allowed=False)
    assert await world.store.enabled_packs(GUILD) == {}
    assert "is on" in await admin("enable", "presidents")
    assert "already" in await admin("enable", "presidents")
    assert "Manage Server" in await admin("disable", "presidents", allowed=False)
    assert "**on**" in await admin("list_packs", allowed=False)
    assert "Turned off" in await admin("disable", "presidents")
    assert "isn't on" in await admin("disable", "presidents")
    assert "no pack" in await admin("enable", "nonsense")


def test_the_default_line_names_the_place_of_birth():
    entry = packs.Entry("a", "A", 12, 20, year=1800, pronoun="he", birth_region="Niles, Ohio")
    assert line(entry) == "He was born in Niles, Ohio 226 years ago, in 1800."


def test_a_message_that_needs_a_missing_birth_region_is_left_off():
    entry = packs.Entry("a", "A", 12, 20, year=1800)
    assert line(entry, message="Born in {birth_region}.") is None


def test_the_birth_region_column_is_read(tmp_path):
    source = tmp_path / "t.csv"
    source.write_text(
        '# name: T\nid,name,month,day,image_url,birth_region\na,Ann,1,1,,"Niles, Ohio"\nb,Bo,1,1,,\n',
        encoding="utf-8",
    )
    assert [e.birth_region for e in packs.read(source).entries] == ["Niles, Ohio", None]


def test_the_default_line_names_the_birthplace():
    entry = packs.Entry("a", "A", 12, 20, year=1995, birth_region="Monbetsu, Hokkaido", birthplace="Arai Farm")
    assert line(entry) == "They were born at Arai Farm in Monbetsu, Hokkaido 31 years ago, in 1995."


async def japanese(world):
    """One entry on December 21 in a pack on Japan's time; 12:00 UTC is still the 20th."""
    entries = [packs.Entry("a", "Ann", 12, 21)]
    world.cog.packs["jp"] = packs.make("jp", "Japan", "", entries, timezone="asia/tokyo")
    await world.store.set_channel(GUILD, CHANNEL)
    await world.store.enable_pack(GUILD, "jp", utc("2026-12-01T00:00"))


async def test_a_pack_follows_its_own_time_zone_by_default(world):
    await japanese(world)
    world.now = utc("2026-12-20T14:59")
    await world.cog.check_packs()
    assert not sent(world)
    world.now = utc("2026-12-20T15:00")  # Midnight in Tokyo.
    await world.cog.check_packs()
    [post] = sent(world)
    assert post["embeds"][0].description.startswith("Today, December 21")


async def test_a_pack_can_follow_the_server_instead(world):
    await japanese(world)
    cog = PacksCog(world.bot, world.store, world.cog.packs)
    i = world.interaction()
    i.permissions = discord.Permissions(manage_guild=True)
    await cog.timezone.callback(cog, i, "jp", "server")
    assert "server's time zone, UTC" in i.response.send_message.call_args.args[0]
    world.now = utc("2026-12-20T15:00")
    await world.cog.check_packs()
    assert not sent(world)
    world.now = utc("2026-12-21T00:00")
    await world.cog.check_packs()
    assert len(sent(world)) == 1


def test_a_pack_time_zone_must_exist():
    with pytest.raises(packs.PackError):
        packs.make("a", "A", "", [packs.Entry("a", "A", 1, 1)], timezone="Mars/Base")


async def timezone_command(world, *args, manage=True):
    cog = PacksCog(world.bot, world.store, world.cog.packs)
    i = world.interaction()
    i.permissions = discord.Permissions(manage_guild=manage)
    await cog.timezone.callback(cog, i, *args)
    return i.response.send_message.call_args.args[0]


async def test_the_pack_time_zone_command_shows_and_changes_the_choice(world):
    await japanese(world)
    assert "its own time zone, Asia/Tokyo" in await timezone_command(world, "jp")
    await timezone_command(world, "jp", "server")
    assert "the server's time zone" in await timezone_command(world, "jp")
    assert "its own time zone" in await timezone_command(world, "jp", "pack")
    assert await world.store.server_zone_packs(GUILD) == set()


async def test_the_pack_time_zone_command_refuses(world):
    await japanese(world)
    assert "Manage Server" in await timezone_command(world, "jp", "server", manage=False)
    assert "isn't on" in await timezone_command(world, "presidents", "server")
    world.cog.packs["presidents"] = make()
    await world.store.enable_pack(GUILD, "presidents", utc("2026-12-01T00:00"))
    assert "no time zone of its own" in await timezone_command(world, "presidents", "server")
    assert await world.store.server_zone_packs(GUILD) == set()


async def test_turning_a_pack_off_resets_its_time_zone(world):
    await japanese(world)
    await timezone_command(world, "jp", "server")
    await world.store.disable_pack(GUILD, "jp")
    await world.store.enable_pack(GUILD, "jp", utc("2026-12-01T00:00"))
    assert await world.store.server_zone_packs(GUILD) == set()


async def test_packs_on_different_clocks_are_posted_separately_when_one_is_late(world):
    await japanese(world)
    world.cog.packs["here"] = packs.make("here", "Here", "", [packs.Entry("b", "Bo", 12, 21)])
    await world.store.enable_pack(GUILD, "here", utc("2026-12-01T00:00"))
    world.now = utc("2026-12-21T16:00")  # December 22 in Tokyo, still the 21st in UTC.
    await world.cog.check_packs()
    first, second = [post["embeds"][0].description for post in sent(world)]
    assert first.startswith("Today, December 21")
    assert not second.startswith("Today")


def test_a_misspelled_header_line_is_reported(tmp_path, caplog):
    source = tmp_path / "t.csv"
    source.write_text(
        "# name: T\n# timezon: Asia/Tokyo\n#,,,,\nid,name,month,day,image_url\na,Ann,1,1,\n",
        encoding="utf-8",
    )
    assert packs.read(source).timezone is None  # Still loaded.
    [warning] = caplog.messages
    assert "t.csv" in warning and "timezon" in warning
