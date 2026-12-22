from conftest import put_picture
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

import guilds
from scripts import messages, posts
from scripts.config import GB, Config
from scripts.message_modal import DefaultMessageModal, MessageModal
from scripts.store import Birthday, Server
from cogs.birthday import BirthdayCog
from cogs.settings import SETTINGS, SettingsCog

GUILD, CHANNEL = 4004, 5005


@pytest.fixture
def admin(store):
    guild = guilds.make_guild()
    cog = BirthdayCog(MagicMock(), store)
    settings = SettingsCog(MagicMock(), store)

    def interaction(top=guilds.HIGH, user_id=77, permissions=None, in_guild=None):
        g = in_guild or guild
        i = MagicMock(guild_id=g.id, guild=g)
        i.permissions = discord.Permissions.all() if permissions is None else permissions
        i.user = MagicMock(id=user_id, mention=f"<@{user_id}>", display_name="Ann")
        i.user.top_role = g.get_role(top)
        i.user.display_avatar.url = "https://cdn.test/a.png"
        i.response.send_message = AsyncMock()
        i.response.send_modal = AsyncMock()
        i.response.defer = AsyncMock()
        i.response.is_done.return_value = False
        i.followup.send = AsyncMock()
        return i

    async def call(command, *args, **who):
        i = interaction(**who)
        await getattr(cog, command).callback(cog, i, *args)
        return i

    async def setting(key, who=None, **options):
        i = interaction(**(who or {}))
        choice = app_commands.Choice(name=key, value=key)
        await settings.settings.callback(settings, i, choice, **options)
        return i

    return SimpleNamespace(
        guild=guild, cog=cog, settings=settings, store=store, call=call,
        setting=setting, interaction=interaction,
    )


def said(interaction):
    return interaction.response.send_message.call_args.args[0]


# Building posts


def member(name="Ann"):
    m = MagicMock(mention="<@77>", display_name=name)
    m.display_avatar.url = "https://cdn.test/a.png"
    return m


DAY = date(2026, 12, 20)


def build(server, guild=None, channel=None, belated=False):
    return posts.build(
        server, guild or guilds.make_guild(), member(), channel, belated=belated, day=DAY
    )


def test_default_post_is_a_card_that_does_not_ping():
    guild = guilds.make_guild()
    post = build(Server(GUILD), guild, guild.get_channel(CHANNEL))
    assert set(post) == {"embed"}
    assert post["embed"].description == "Today, December 20, is Ann's birthday! 🎂"
    assert post["embed"].color.value == posts.DEFAULT_COLOR
    assert post["embed"].thumbnail.url == "https://cdn.test/a.png"


def test_belated_post():
    post = build(Server(GUILD), belated=True)
    assert post["embed"].description == "December 20 was Ann's birthday! 🎂"


def test_custom_text_is_a_new_paragraph_after_the_default():
    post = build(Server(GUILD, message="Cake in {server}!", belated_message="Sorry!"))
    assert post["embed"].description == (
        "Today, December 20, is Ann's birthday! 🎂\n\nCake in " + guilds.make_guild().name + "!"
    )
    late = build(Server(GUILD, message="Cake", belated_message="Sorry!"), belated=True)
    assert late["embed"].description == "December 20 was Ann's birthday! 🎂\n\nSorry!"


def test_the_date_follows_the_birthday_itself():
    for day, text in ((date(2026, 2, 28), "February 28"), (date(2027, 9, 30), "September 30")):
        post = posts.build(
            Server(GUILD), guilds.make_guild(), member(), None, belated=True, day=day
        )
        assert post["embed"].description.startswith(text)


def test_a_mention_is_added_above_the_card_when_the_text_has_user():
    assert build(Server(GUILD, message="Hi {user}"))["content"] == "<@77>"
    assert build(Server(GUILD, belated_message="Hi {User}"), belated=True)["content"] == "<@77>"


def test_without_user_nobody_is_pinged():
    assert "content" not in build(Server(GUILD, message="Happy day, {name}"))


@pytest.mark.parametrize("color", [0, 0x123456])
def test_embed_color(color):
    assert build(Server(GUILD, embed_color=color))["embed"].color.value == color


PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 20


def uploading_guild():
    perms = guilds.perms(manage_roles=True, embed_links=True, attach_files=True)
    return guilds.make_guild(bot_permissions=perms)


def build_with_picture(server, guild):
    return posts.build(
        server, guild, member(), guild.get_channel(CHANNEL), belated=False, day=DAY,
        picture=("birthday.png", PNG),
    )


def test_embed_picture_is_attached():
    post = build_with_picture(Server(GUILD, pictures=True), uploading_guild())
    assert post["embed"].image.url == "attachment://birthday.png"
    assert post["file"].filename == "birthday.png"
    assert post["file"].fp.read() == PNG


def test_picture_is_skipped_without_attach_files():
    guild = guilds.make_guild()  # The bot can't attach files here.
    server = Server(GUILD, CHANNEL, pictures=True)
    post = build_with_picture(server, guild)
    assert "file" not in post and not post["embed"].image
    assert "Attach Files" in posts.problems(server, guild, guild.get_channel(CHANNEL))[0]


def test_picture_is_dropped_with_the_plain_text_fallback():
    # Attach Files but no Embed Links: the card can't show, so the post is plain text.
    guild = guilds.make_guild(bot_permissions=guilds.perms(attach_files=True))
    assert set(build_with_picture(Server(GUILD, pictures=True), guild)) == {"content"}


def test_no_attach_files_warning_when_pictures_are_off():
    guild = guilds.make_guild()
    server = Server(GUILD, CHANNEL, pictures=False)
    assert posts.problems(server, guild, guild.get_channel(CHANNEL)) == []


def test_embed_without_picture_has_no_image():
    guild = guilds.make_guild()
    assert not build(Server(GUILD), guild, guild.get_channel(CHANNEL))["embed"].image


async def test_pictures_only_appear_where_the_server_allows_them(admin):
    await put_picture(admin.store, GUILD, 77, "birthday.png", PNG)
    got = admin.cog.picture_for
    assert await got(Server(GUILD, pictures=True), 77) == ("birthday.png", PNG)
    assert await got(Server(GUILD, pictures=True), 78) is None
    assert await got(Server(GUILD, pictures=False), 77) is None


def test_embed_falls_back_without_permission():
    guild = guilds.make_guild(bot_permissions=guilds.perms(manage_roles=True))
    post = build(Server(GUILD), guild, guild.get_channel(CHANNEL))
    assert list(post) == ["content"]


def test_problems():
    guild = guilds.make_guild()
    channel = guild.get_channel(CHANNEL)
    assert "off" in posts.problems(Server(GUILD), guild, None)[0]
    assert "no longer" in posts.problems(Server(GUILD, 1), guild, None)[0]
    assert (
        "can't post" in posts.problems(Server(GUILD, 6006), guild, guild.get_channel(6006))[0]
    )
    assert posts.problems(Server(GUILD, CHANNEL), guild, channel) == []

    limited = guilds.make_guild(bot_permissions=guilds.perms(manage_roles=True))
    channel = limited.get_channel(CHANNEL)
    assert (
        "Embed Links" in posts.problems(Server(GUILD, CHANNEL), limited, channel)[0]
    )


# /birthday message


async def submit(admin, message, belated="", permissions=None):
    modal = MessageModal(admin.store, await admin.store.server(GUILD))
    modal.message._value, modal.belated._value = message, belated
    i = admin.interaction(permissions=permissions)
    await modal.on_submit(i)
    return said(i)


async def test_popup_is_prefilled(admin):
    await admin.store.set_messages(GUILD, "Custom {user}", None)
    modal = (await admin.setting("message")).response.send_modal.call_args.args[0]
    assert modal.message.default == "Custom {user}"
    assert modal.belated.default is None  # Nothing added yet, and the default isn't shown.


async def test_save_both(admin):
    assert "added" in await submit(admin, "On {user}", "Late {user}")
    server = await admin.store.server(GUILD)
    assert (server.message, server.belated_message) == ("On {user}", "Late {user}")


async def test_clearing_resets_each_box_separately(admin):
    await admin.store.set_messages(GUILD, "A", "B")
    await submit(admin, "", "B")
    server = await admin.store.server(GUILD)
    assert (server.message, server.belated_message) == (None, "B")


async def test_permission_is_rechecked_on_submit(admin):
    text = await submit(admin, "Hacked", permissions=discord.Permissions.none())
    assert "Manage Server" in text
    assert (await admin.store.server(GUILD)).message is None


@pytest.mark.parametrize("box", ["message", "belated"])
async def test_too_long_is_rejected(admin, box):
    long = "{server}" * 11
    text = await submit(
        admin, long if box == "message" else "", long if box == "belated" else ""
    )
    assert "Not saved" in text
    assert await admin.store.server(GUILD) == Server(GUILD)


async def test_warnings(admin):
    text = await submit(admin, "Happy birthday {nmae}")
    assert "{nmae}" in text and "Add `{user}`" in text


async def test_no_ping_hint_when_user_is_used(admin):
    assert "Add `{user}`" not in await submit(admin, "Hello {User}")


async def test_no_hint_or_added_text_when_both_boxes_are_empty(admin):
    text = await submit(admin, "", "")
    assert "**none**" in text and "Add `{user}`" not in text


async def test_length_counts_the_default_message_too(admin):
    # Ten of these fill 2000 characters alone, so there's no room left for the default.
    assert "Not saved" not in await submit(admin, "{server}" * 9)
    assert "Not saved" in await submit(admin, "{server}" * 10)


async def test_many_unknown_placeholders_still_fit_in_a_reply(admin):
    text = await submit(admin, " ".join(f"{{x{n}}}" for n in range(150)))
    assert len(text) <= 2000


async def test_modal_error_is_answered(admin):
    modal = MessageModal(admin.store, Server(GUILD))
    i = admin.interaction()
    await modal.on_error(i, RuntimeError("boom"))
    assert "went wrong" in said(i)


# /birthday preview


async def test_preview_is_private_and_pings_nobody(admin):
    i = await admin.call("preview")
    sent = i.response.send_message.call_args.kwargs
    assert sent["ephemeral"] is True
    assert sent["allowed_mentions"].everyone is False
    assert sent["allowed_mentions"].users is False
    assert i.followup.send.call_args.kwargs["ephemeral"] is True


async def test_preview_records_nothing(admin):
    await admin.call("preview")
    await admin.call("preview", True)
    async with admin.store._db.execute("SELECT COUNT(*) FROM announcements") as cursor:
        assert await cursor.fetchone() == (0,)


async def test_preview_matches_the_settings(admin):
    await admin.store.set_channel(GUILD, CHANNEL)
    await admin.store.set_messages(GUILD, "On {name}", "Late {name}")
    await admin.store.set_embed(GUILD, 0x123456)
    for belated, ends in ((False, "birthday! 🎂\n\nOn Ann"), (True, "birthday! 🎂\n\nLate Ann")):
        sent = (await admin.call("preview", belated)).response.send_message.call_args.kwargs
        assert sent["embed"].description.endswith(ends)
        assert sent["embed"].color.value == 0x123456


async def test_preview_dates_come_from_the_clock_and_the_server_zone(admin):
    # 23:30 UTC on the 19th is already the 20th in Tokyo.
    clock = lambda: datetime(2026, 12, 19, 23, 30, tzinfo=UTC)  # noqa: E731
    cog = BirthdayCog(MagicMock(), admin.store, clock=clock)
    await admin.store.set_timezone(GUILD, "Asia/Tokyo")
    for belated, expected in ((False, "Today, December 20, is"), (True, "December 19 was")):
        i = admin.interaction()
        await cog.preview.callback(cog, i, belated)
        description = i.response.send_message.call_args.kwargs["embed"].description
        assert description.startswith(expected)


# /birthday embed


async def test_changing_pictures_keeps_the_color(admin):
    await admin.setting("color", color="#123456")
    await admin.setting("pictures", pictures=True)
    server = await admin.store.server(GUILD)
    assert (server.embed_color, server.pictures) == (0x123456, True)


async def test_giving_no_value_shows_the_setting_and_changes_nothing(admin):
    assert "#F47FFF" in said(await admin.setting("color"))
    assert "can't add" in said(await admin.setting("pictures"))
    assert "No announcement channel" in said(await admin.setting("channel"))
    assert "UTC" in said(await admin.setting("timezone"))
    assert "no birthday role" in said(await admin.setting("role"))
    assert await admin.store.server(GUILD) == Server(GUILD)
    await admin.setting("color", color="#123456")
    await admin.setting("pictures", pictures=True)
    assert "#123456" in said(await admin.setting("color"))
    assert "/birthday picture" in said(await admin.setting("pictures"))


def test_there_is_no_setting_for_plain_text(admin):
    assert "plain" not in " ".join(label.lower() for label, _ in SETTINGS.values())
    assert [p.name for p in admin.settings.settings.parameters][0] == "setting"


def attachment(data=PNG, size=None):
    return MagicMock(size=len(data) if size is None else size, read=AsyncMock(return_value=data))


async def with_birthday(admin, user_id=77, pictures=True):
    saved = datetime(2026, 1, 1, tzinfo=UTC)
    await admin.store.save(Birthday(GUILD, user_id, 5, 5, None, saved))
    await admin.store.set_embed(GUILD, None, pictures)


def followup(interaction):
    return interaction.followup.send.call_args.args[0]


async def test_pictures_setting_is_off_by_default_and_kept(admin):
    assert (await admin.store.server(GUILD)).pictures is False
    assert "/birthday picture" in said(await admin.setting("pictures", pictures=True))
    await admin.setting("color", color="#123456")  # Another setting keeps it.
    assert (await admin.store.server(GUILD)).pictures is True
    assert "can't add" in said(await admin.setting("pictures", pictures=False))
    assert (await admin.store.server(GUILD)).pictures is False


async def test_picture_is_saved(admin):
    await with_birthday(admin)
    i = await admin.call("picture", attachment())
    i.response.defer.assert_awaited_once()
    assert "PNG picture" in followup(i)
    assert await admin.store.get_picture(GUILD, 77) == ("birthday.png", PNG)


async def test_picture_can_be_replaced(admin):
    await with_birthday(admin)
    await admin.call("picture", attachment())
    gif = b"GIF89a" + b"y" * 10
    await admin.call("picture", attachment(gif))
    assert await admin.store.get_picture(GUILD, 77) == ("birthday.gif", gif)


async def test_pictures_belong_to_the_person(admin):
    await with_birthday(admin, 77)
    await with_birthday(admin, 78)
    await put_picture(admin.store, GUILD, 78, "birthday.png", b"theirs")
    await admin.call("picture", attachment())
    assert await admin.store.get_picture(GUILD, 78) == ("birthday.png", b"theirs")
    await admin.call("picture", None)
    assert await admin.store.get_picture(GUILD, 77) is None
    assert await admin.store.get_picture(GUILD, 78) == ("birthday.png", b"theirs")


async def test_picture_needs_the_server_to_allow_it(admin):
    await with_birthday(admin, pictures=False)
    assert "hasn't turned on" in said(await admin.call("picture", attachment()))
    assert await admin.store.get_picture(GUILD, 77) is None


async def test_picture_needs_a_birthday(admin):
    await admin.store.set_embed(GUILD, None, True)
    assert "Save your birthday first" in said(await admin.call("picture", attachment()))


async def test_picture_can_be_removed_even_when_pictures_are_off(admin):
    await with_birthday(admin)
    await admin.call("picture", attachment())
    await admin.store.set_embed(GUILD, None, False)
    assert "Removed" in said(await admin.call("picture", None))
    assert "don't have" in said(await admin.call("picture", None))


@pytest.mark.parametrize(
    "data",
    [b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"MZ" + b"x" * 50, b"", b"RIFF1234WAVE"],
)
async def test_picture_must_be_a_picture(admin, data):
    await with_birthday(admin)
    i = await admin.call("picture", attachment(data))
    assert "isn't a PNG, JPEG, GIF or WebP" in followup(i)
    assert await admin.store.get_picture(GUILD, 77) is None


async def test_picture_that_is_too_big(admin):
    await with_birthday(admin)
    i = await admin.call("picture", attachment(size=messages.PICTURE_LIMIT + 1))
    assert "too big" in said(i)
    i.response.defer.assert_not_called()


async def test_picture_whose_real_size_is_too_big(admin):
    await with_birthday(admin)
    big = PNG + b"x" * messages.PICTURE_LIMIT
    i = await admin.call("picture", attachment(big, size=10))  # Discord's size was wrong.
    assert "isn't a" in followup(i)
    assert await admin.store.get_picture(GUILD, 77) is None


async def test_picture_that_cannot_be_downloaded(admin):
    await with_birthday(admin)
    broken = attachment()
    broken.read.side_effect = discord.HTTPException(MagicMock(status=500), "boom")
    assert "couldn't download" in followup(await admin.call("picture", broken))


def cog_with_room_for(admin, nbytes):
    config = Config(nbytes / GB)
    return BirthdayCog(MagicMock(), admin.store, config=config)


async def test_picture_is_refused_when_there_is_no_storage_space(admin):
    await with_birthday(admin)
    await put_picture(admin.store, GUILD, 99, "birthday.png", b"x" * 80)
    cog = cog_with_room_for(admin, 100)  # 20 bytes left, and the picture needs 28.
    i = admin.interaction()
    await cog.picture.callback(cog, i, attachment())
    assert "enough storage space" in followup(i)
    assert await admin.store.get_picture(GUILD, 77) is None
    assert await admin.store.get_picture(GUILD, 99) == ("birthday.png", b"x" * 80)


async def test_picture_that_fits_is_saved_when_space_is_tight(admin):
    await with_birthday(admin)
    await put_picture(admin.store, GUILD, 99, "birthday.png", b"x" * 80)
    cog = cog_with_room_for(admin, 100)
    small = b"\x89PNG\r\n\x1a\n" + b"x" * 5  # 13 bytes.
    i = admin.interaction()
    await cog.picture.callback(cog, i, attachment(small))
    assert "PNG picture" in followup(i)
    assert await admin.store.get_picture(GUILD, 77) == ("birthday.png", small)


async def test_replacing_your_picture_when_full_is_allowed_if_it_fits(admin):
    await with_birthday(admin)
    await put_picture(admin.store, GUILD, 77, "birthday.png", b"x" * 90)
    cog = cog_with_room_for(admin, 100)
    i = admin.interaction()
    await cog.picture.callback(cog, i, attachment())  # 28 bytes replace 90.
    assert "PNG picture" in followup(i)


async def test_a_refused_replacement_keeps_the_old_picture_and_says_why(admin):
    await with_birthday(admin)
    await put_picture(admin.store, GUILD, 77, "birthday.png", b"old")
    await put_picture(admin.store, GUILD, 99, "birthday.png", b"x" * 90)
    cog = cog_with_room_for(admin, 100)
    i = admin.interaction()
    await cog.picture.callback(cog, i, attachment())
    assert "enough storage space" in followup(i)
    assert await admin.store.get_picture(GUILD, 77) == ("birthday.png", b"old")


async def test_purge_removes_the_picture(admin):
    await with_birthday(admin, 9)
    await put_picture(admin.store, GUILD, 9, "birthday.png", PNG)
    await admin.call("purge", MagicMock(id=9, mention="<@9>"))
    assert await admin.store.get_picture(GUILD, 9) is None


@pytest.mark.parametrize(
    "data, extension",
    [
        (PNG, "png"),
        (b"\xff\xd8\xff\xe0" + b"x" * 8, "jpg"),
        (b"GIF89a" + b"x" * 8, "gif"),
        (b"GIF87a" + b"x" * 8, "gif"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "webp"),
    ],
)
def test_pictures_are_recognised_by_content(data, extension):
    assert messages.sniff_image(data) == extension


async def test_embed_color_can_be_changed(admin):
    await admin.setting("color", color="#123456")
    await admin.setting("color", color="#654321")
    assert (await admin.store.server(GUILD)).embed_color == 0x654321


async def test_bad_color_changes_nothing(admin):
    assert "hex" in said(await admin.setting("color", color="pink"))
    assert await admin.store.server(GUILD) == Server(GUILD)


# /birthday role


async def choose(admin, role_id, guild=None, **who):
    guild = guild or admin.guild
    return said(await admin.setting("role", who={**who, "in_guild": guild}, role=guild.get_role(role_id)))


async def test_safe_role_is_saved(admin):
    assert "will be given" in await choose(admin, guilds.PARTY)
    assert (await admin.store.server(GUILD)).role_id == guilds.PARTY


@pytest.mark.parametrize(
    "role_id,reason",
    [
        (guilds.ADMIN, "Administrator"),
        (guilds.HIGH, "above my role"),
        (guilds.INTEGRATION, "integration"),
    ],
)
async def test_unsafe_role_is_refused(admin, role_id, reason):
    assert reason in await choose(admin, role_id)
    assert (await admin.store.server(GUILD)).role_id is None


@pytest.mark.parametrize("top", [GUILD, guilds.PARTY])
async def test_cannot_hand_out_a_role_not_below_your_own(admin, top):
    assert "highest role" in await choose(admin, guilds.PARTY, top=top)
    assert (await admin.store.server(GUILD)).role_id is None


async def test_owner_can_pick_any_safe_role(admin):
    text = await choose(admin, guilds.PARTY, top=GUILD, user_id=admin.guild.owner_id)
    assert "will be given" in text


async def test_role_access_warning(admin):
    guild = guilds.make_guild(
        overwrites=[(guilds.PARTY, {"view_channel": True})],
        everyone_overwrite={"view_channel": True},
    )
    assert "Careful" in await choose(admin, guilds.PARTY, guild=guild)


async def test_role_off(admin):
    await admin.store.set_role(GUILD, guilds.PARTY)
    assert "off" in said(await admin.setting("role", off=True))
    assert (await admin.store.server(GUILD)).role_id is None


# Purging


async def test_purge_erases_everything_about_a_user(admin):
    from datetime import UTC, date, datetime

    from scripts.store import Birthday

    saved, day = datetime(2026, 1, 1, tzinfo=UTC), date(2026, 5, 5)
    mine, other = Birthday(GUILD, 9, 5, 5, None, saved), Birthday(GUILD, 10, 5, 5, None, saved)
    for b in (mine, other):
        await admin.store.save(b)
        await admin.store.claim(b, day)
        await admin.store.start_day(b, day, datetime(2026, 5, 6, tzinfo=UTC))
    user = MagicMock(id=9, mention="<@9>")
    leaver = "<@" + "10" * 9 + ">"  # Someone who left, so only their ID is known.
    await admin.store.save(Birthday(GUILD, int("10" * 9), 5, 5, None, saved))

    assert "Erased" in followup(await admin.call("purge", user))
    assert "Erased" in followup(await admin.call("purge", None, leaver))
    assert await admin.store.get(GUILD, int("10" * 9)) is None

    assert await admin.store.get(GUILD, 9) is None
    assert not await admin.store.was_announced(mine, day)
    assert await admin.store.get(GUILD, 10) == other  # Others are untouched.
    assert await admin.store.was_announced(other, day)
    assert "Nothing is saved" in followup(await admin.call("purge", user))


async def test_purge_answers_discord_before_erasing(admin, monkeypatch):
    i = admin.interaction()

    async def erase(guild_id, user_id):
        i.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        return True

    monkeypatch.setattr(admin.store, "purge", erase)
    await admin.cog.purge.callback(admin.cog, i, MagicMock(id=9), None)

    assert "Erased" in followup(i)
    assert i.followup.send.call_args.kwargs == {"ephemeral": True}


@pytest.mark.parametrize("args", [(), (MagicMock(id=9), "123456789012345678")])
async def test_purge_needs_exactly_one_target(admin, args):
    assert "either" in said(await admin.call("purge", *args))


@pytest.mark.parametrize("text", ["abc", "123", "-123456789012345678", "9" * 30, ""])
async def test_purge_rejects_a_bad_id(admin, text):
    assert "isn't a user ID" in said(await admin.call("purge", None, text))


# Permissions


@pytest.mark.parametrize("command", ["preview", "purge"])
def test_manage_server_is_required(admin, command):
    check = getattr(admin.cog, command).checks[0]
    with pytest.raises(app_commands.MissingPermissions):
        check(MagicMock(permissions=discord.Permissions(manage_roles=True)))


@pytest.mark.parametrize("key", list(SETTINGS))
async def test_every_setting_needs_manage_server(admin, key):
    nothing = discord.Permissions(manage_roles=True)
    i = await admin.setting(key, who={"permissions": nothing})
    assert "Manage Server" in said(i)
    assert await admin.store.server(GUILD) == Server(GUILD)


async def test_the_role_also_needs_manage_roles(admin):
    only_server = discord.Permissions(manage_guild=True)
    i = await admin.setting(
        "role", who={"permissions": only_server}, role=admin.guild.get_role(guilds.PARTY)
    )
    assert "need the Manage Roles permission" in said(i)
    assert (await admin.store.server(GUILD)).role_id is None
    i = await admin.setting("role", who={"permissions": discord.Permissions.none()})
    assert "Manage Server and Manage Roles" in said(i)
    both = discord.Permissions(manage_guild=True, manage_roles=True)
    i = await admin.setting(
        "role", who={"permissions": both}, role=admin.guild.get_role(guilds.PARTY)
    )
    assert "will be given" in said(i)


async def test_options_for_another_setting_are_refused(admin):
    text = said(await admin.setting("channel", color="#123456"))
    assert "doesn't use `color`" in text
    text = said(await admin.setting("role", pictures=True, off=True))
    assert "`pictures`" in text
    assert await admin.store.server(GUILD) == Server(GUILD)


async def test_role_and_off_together_are_refused(admin):
    text = said(await admin.setting("role", role=admin.guild.get_role(guilds.PARTY), off=True))
    assert "not both" in text
    assert (await admin.store.server(GUILD)).role_id is None


# Channel and time zone


def channel_with(**allowed):
    channel = MagicMock(id=CHANNEL, mention=f"<#{CHANNEL}>")
    channel.permissions_for.return_value = discord.Permissions(**allowed)
    return channel


async def test_channel_saved(admin):
    channel = channel_with(view_channel=True, send_messages=True)
    assert "will be announced" in said(await admin.setting("channel", channel=channel))
    assert (await admin.store.server(GUILD)).channel_id == CHANNEL
    assert f"<#{CHANNEL}>" in said(await admin.setting("channel"))


@pytest.mark.parametrize("missing", ["view_channel", "send_messages"])
async def test_channel_rejected_without_permission(admin, missing):
    allowed = {"view_channel": True, "send_messages": True, missing: False}
    text = said(await admin.setting("channel", channel=channel_with(**allowed)))
    assert "can't post" in text
    assert (await admin.store.server(GUILD)).channel_id is None


async def test_server_timezone(admin):
    await admin.setting("timezone", timezone="asia/tokyo")
    assert (await admin.store.server(GUILD)).timezone == "Asia/Tokyo"
    assert "Asia/Tokyo" in said(await admin.setting("timezone"))
    assert "don't know" in said(await admin.setting("timezone", timezone="nowhere"))
    assert (await admin.store.server(GUILD)).timezone == "Asia/Tokyo"


async def test_error_names_both_permissions(admin):
    i = admin.interaction()
    error = app_commands.MissingPermissions(["manage_guild", "manage_roles"])
    await admin.cog.cog_app_command_error(i, error)
    assert "Manage Server and Manage Roles" in said(i)


async def test_check_safely_runs_roles_even_if_announcements_fail(admin, monkeypatch):
    monkeypatch.setattr(admin.cog, "check_birthdays", AsyncMock(side_effect=OSError))
    roles = AsyncMock(side_effect=OSError)
    monkeypatch.setattr(admin.cog.roles, "check", roles)
    await admin.cog.check_safely()
    roles.assert_awaited_once()


# The default message


async def submit_default(store, day, late, allowed=True):
    modal = DefaultMessageModal(store, await store.server(GUILD))
    modal.message._value, modal.belated._value = day, late
    i = MagicMock(guild_id=GUILD)
    i.permissions = discord.Permissions(manage_guild=allowed)
    i.response.send_message = AsyncMock()
    await modal.on_submit(i)
    return i.response.send_message.call_args.args[0]


async def test_the_default_message_can_be_rewritten_and_restored(store):
    text = await submit_default(store, "HBD {name} ({date})", messages.DEFAULT_BELATED)
    assert "**yours**" in text and "**built-in**" in text
    server = await store.server(GUILD)
    assert (server.default_message, server.default_belated) == ("HBD {name} ({date})", None)
    await store.set_messages(GUILD, "Extra", None)
    server = await store.server(GUILD)
    assert messages.template(server, False) == "HBD {name} ({date})\n\nExtra"
    await submit_default(store, "  ", "")
    assert (await store.server(GUILD)).default_message is None


@pytest.mark.parametrize("bad", ["Happy birthday!", "{name} " * 40])
async def test_a_bad_default_message_is_not_saved(store, bad):
    assert "Not saved" in await submit_default(store, bad, "")
    assert (await store.server(GUILD)).default_message is None


async def test_only_admins_save_the_default_message(store):
    assert "Manage Server" in await submit_default(store, "{name}", "", allowed=False)
    assert (await store.server(GUILD)).default_message is None
