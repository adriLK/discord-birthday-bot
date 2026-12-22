"""The real bot in a subprocess, talking to a fake Discord on localhost."""

from conftest import put_picture
import asyncio
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import fake_discord as fake
from scripts.store import Birthday, BirthdayStore, RoleGrant

RUNNER = Path(__file__).with_name("run_bot.py")


def option(name, value, kind=3):
    return {"name": name, "value": value, "type": kind}


class RunningBot:
    def __init__(self, database: Path) -> None:
        self.database = database
        self.discord = fake.FakeDiscord()
        self.output = ""

    async def __aenter__(self):
        await self.discord.start()
        self.process = await asyncio.create_subprocess_exec(
            sys.executable,
            str(RUNNER),
            self.discord.address,
            str(self.database),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            # A console of its own, so the test's Ctrl+C can't reach anything else.
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._reader = asyncio.create_task(self._read())
        try:
            await self.wait_for_output("Ready as")
        except BaseException:
            await self.__aexit__()
            raise
        return self

    async def _read(self) -> None:
        while line := await self.process.stdout.readline():
            self.output += line.decode("utf-8", "replace")

    async def wait_for_output(self, text: str) -> None:
        for _ in range(250):
            if text in self.output:
                return
            await asyncio.sleep(0.1)
        raise AssertionError(f"Never saw {text!r}:\n{self.output}")

    async def ctrl_c(self) -> int:
        self.process.stdin.write(b"stop\n")
        await self.process.stdin.drain()
        code = await asyncio.wait_for(self.process.wait(), 15)
        await self._reader
        return code

    async def __aexit__(self, *error) -> None:
        if self.process.returncode is None:
            self.process.kill()
            await self.process.wait()
        await self._reader
        await self.discord.stop()

    async def command(self, name, *options, user=fake.OTHER, resolved=None) -> str:
        data = {
            "name": "birthday",
            "options": [{"name": name, "type": 1, "options": list(options)}],
        }
        if resolved:
            data["resolved"] = resolved
        reply = (await self.discord.interact(data, user))["data"]
        assert reply.get("flags", 0) & 64, "replies should be private"
        return reply["content"]

    async def setting(self, key, *options, user=fake.OWNER, resolved=None) -> str:
        data = {"name": "settings", "options": [option("setting", key), *options]}
        if resolved:
            data["resolved"] = resolved
        reply = (await self.discord.interact(data, user))["data"]
        assert reply.get("flags", 0) & 64, "replies should be private"
        return reply["content"]

    async def choose_channel(self, channel_id, user=fake.OWNER) -> str:
        info = fake.channel(channel_id) | {"permissions": str(fake.ALL_PERMISSIONS)}
        return await self.setting(
            "channel",
            option("channel", channel_id, 7),
            user=user,
            resolved={"channels": {channel_id: info}},
        )

    async def wait_for_posts(self, count: int) -> None:
        for _ in range(100):
            if len(self.discord.posts) >= count:
                return
            await asyncio.sleep(0.1)
        raise AssertionError(f"Expected {count} posts:\n{self.output}")


@pytest.fixture
def database(tmp_path):
    return tmp_path / "test.db"


async def seed(database, user=fake.OTHER, days_ago=0):
    now = datetime.now(UTC)
    day = (now - timedelta(days=days_ago)).date()
    store = await BirthdayStore.open(database)
    await store.set_channel(int(fake.GUILD), int(fake.CHANNEL))
    saved = now - timedelta(days=30)
    await store.save(Birthday(int(fake.GUILD), int(user), day.month, day.day, None, saved))
    await store.close()


async def test_registration_meets_discords_rules(database):
    async with RunningBot(database) as bot:
        assert bot.discord.intents == 1
        commands = {c["name"]: c for c in bot.discord.commands}
        assert set(commands) == {"test", "birthday", "settings", "packs"}

        group = commands["birthday"]
        assert group["dm_permission"] is False or group["contexts"] == [0]
        names = {o["name"] for o in group["options"]}
        assert names == {
            *("set", "show", "remove", "upcoming", "picture", "copy"),
            *("preview", "purge"),
        }
        assert "settings" in commands

        def validate(node):
            assert re.fullmatch(r"[-_a-z0-9]{1,32}", node["name"])
            assert 1 <= len(node["description"]) <= 100, node["name"]
            children = node.get("options") or []
            assert len(children) <= 25
            required = [o.get("required", False) for o in children]
            assert required == sorted(required, reverse=True), "required options go first"
            assert len(node.get("choices") or []) <= 25
            for child in children:
                validate(child)

        for command in commands.values():
            validate(command)

        def size(node):
            own = len(node["name"]) + len(node["description"])
            choices = sum(
                len(c["name"]) + len(str(c["value"])) for c in node.get("choices") or []
            )
            return own + choices + sum(size(child) for child in node.get("options") or [])

        assert size(group) <= 8000, "Discord's limit for one command and its subcommands"
        assert await bot.ctrl_c() == 0


async def test_packs_from_file_to_post(database):
    today = datetime.now(UTC)
    (database.parent / "packs").mkdir()
    (database.parent / "packs" / "test.csv").write_text(
        "# name: Test\nid,name,month,day,image_url\n"
        f"a,Ann Example,{today.month},{today.day},https://example.com/a.png\n",
        encoding="utf-8",
    )
    async with RunningBot(database) as bot:
        await bot.choose_channel(fake.CHANNEL)

        async def pack_command(name, *options):
            data = {"name": "packs", "options": [{"name": name, "type": 1, "options": list(options)}]}
            return (await bot.discord.interact(data, fake.OWNER))["data"]["content"]

        assert "off" in await pack_command("list")
        sample = await bot.discord.interact(
            {"name": "packs", "options": [{"name": "preview", "type": 1, "options": [option("pack", "test")]}]},
            fake.OWNER,
        )
        assert "Ann Example" in sample["data"]["embeds"][0]["description"]
        assert sample["data"]["flags"] & 64 and not bot.discord.posts
        assert "is on" in await pack_command("enable", option("pack", "test"))
        listed = await bot.command("upcoming", option("show", "test"))
        assert "Ann Example" in listed
        assert await bot.ctrl_c() == 0

    async with RunningBot(database) as bot:  # The check at startup posts it.
        await bot.wait_for_posts(1)
        [post] = bot.discord.posts
        assert "is Ann Example's birthday!" in post["embeds"][0]["description"]
        assert post["embeds"][0]["image"]["url"] == "https://example.com/a.png"
        assert await bot.ctrl_c() == 0
        assert "Traceback" not in bot.output, bot.output


async def test_every_command(database):
    async with RunningBot(database) as bot:
        assert "Manage Server" in await bot.choose_channel(fake.CHANNEL, user=fake.OTHER)
        zone = option("timezone", "Asia/Tokyo")
        assert "Manage Server" in await bot.setting("timezone", zone, user=fake.OTHER)

        assert "can't post" in await bot.choose_channel(fake.PRIVATE)
        assert "will be announced" in await bot.choose_channel(fake.CHANNEL)
        assert "Asia/Tokyo" in await bot.setting("timezone", zone, user=fake.OWNER)

        date = option("month", 2, 4), option("day", 29, 4)
        saved = await bot.command("set", *date)
        assert "February 29" in saved and "server's default" in saved
        saved = await bot.command("set", *date, option("timezone", "America/Los_Angeles"))
        assert "your setting" in saved
        bad = await bot.command("set", option("month", 4, 4), option("day", 31, 4))
        assert "doesn't have" in bad

        assert "America/Los_Angeles" in await bot.command("show")
        resolved = {"users": {fake.OTHER: fake.user(fake.OTHER)}}
        shown = await bot.command(
            "show", option("user", fake.OTHER, 6), user=fake.OWNER, resolved=resolved
        )
        assert "February 29" in shown and "Los_Angeles" not in shown

        assert f"<@{fake.OTHER}>" in await bot.command("upcoming")
        assert "Deleted" in await bot.command("remove")
        assert "No birthdays" in await bot.command("upcoming")

        tested = (await bot.discord.interact({"name": "test"}, fake.OTHER))["data"]
        assert tested["content"] == "The bot is working!"

        assert await bot.ctrl_c() == 0
        assert "Traceback" not in bot.output, bot.output


@pytest.mark.parametrize("command", ["set", "settings"])
async def test_autocomplete(database, command):
    async with RunningBot(database) as bot:
        typed = option("timezone", "toky") | {"focused": True}
        if command == "set":
            data = {"name": "birthday", "options": [{"name": "set", "type": 1, "options": [typed]}]}
        else:
            data = {"name": "settings", "options": [option("setting", "timezone"), typed]}
        reply = await bot.discord.interact(data, fake.OWNER, kind=4)
        assert reply["type"] == 8
        assert reply["data"]["choices"][0]["value"] == "Asia/Tokyo"
        assert await bot.ctrl_c() == 0


async def test_posts_on_startup_and_not_again_after_restart(database):
    await seed(database)
    async with RunningBot(database) as bot:
        await bot.wait_for_posts(1)
        post = bot.discord.posts[0]
        assert post["channel_id"] == fake.CHANNEL
        # The default message doesn't mention anyone, and is a card.
        assert not post.get("content")
        description = post["embeds"][0]["description"]
        assert description.startswith("Today, ") and description.endswith("'s birthday! 🎂")
        mentions = post["allowed_mentions"]
        assert [str(user) for user in mentions["users"]] == [fake.OTHER]
        assert "everyone" not in mentions.get("parse", [])
        assert await bot.ctrl_c() == 0

    async with RunningBot(database) as bot:
        await asyncio.sleep(1)
        assert bot.discord.posts == []
        assert await bot.ctrl_c() == 0


async def test_belated_post_after_downtime(database):
    await seed(database, days_ago=2)
    async with RunningBot(database) as bot:
        await bot.wait_for_posts(1)
        description = bot.discord.posts[0]["embeds"][0]["description"]
        assert " was " in description and description.endswith("'s birthday! 🎂")
        assert not description.startswith("Today")
        assert await bot.ctrl_c() == 0


async def test_departed_member_is_not_announced(database):
    await seed(database, user="9999")
    async with RunningBot(database) as bot:
        await asyncio.sleep(1)
        assert bot.discord.posts == []
        assert await bot.ctrl_c() == 0


async def test_ctrl_c_during_a_send_neither_loses_nor_repeats_it(database):
    await seed(database)
    bot = RunningBot(database)
    bot.discord.send_delay = 2
    async with bot:
        await asyncio.wait_for(bot.discord.send_started.wait(), 15)
        assert await bot.ctrl_c() == 0
        assert len(bot.discord.posts) == 1

    async with RunningBot(database) as restarted:
        await asyncio.sleep(1)
        assert restarted.discord.posts == []
        assert await restarted.ctrl_c() == 0


def label_rows(modal, *values):
    rows = []
    for label, value in zip(modal["components"], values, strict=True):
        assert label["type"] == 18 and len(label["label"]) <= 45
        assert len(label["description"]) <= 100
        box = label["component"]
        answer = {"type": 4, "id": 2, "custom_id": box["custom_id"], "value": value}
        rows.append({"type": 18, "id": 1, "component": answer})
    return {"custom_id": modal["custom_id"], "components": rows}


async def open_modal(bot, user=fake.OWNER):
    data = {"name": "settings", "options": [option("setting", "message")]}
    reply = await bot.discord.interact(data, user)
    assert reply["type"] == 9
    assert len(reply["data"]["title"]) <= 45
    return reply["data"]


async def test_message_popup_saves_and_resets(database):
    async with RunningBot(database) as bot:
        modal = await open_modal(bot)
        # Nothing is added until an admin adds it, and the default isn't shown.
        assert [box["component"].get("value", "") for box in modal["components"]] == ["", ""]
        answers = label_rows(modal, "Yay {user} in {server}", "Late {name}")
        saved = await bot.discord.interact(answers, fake.OWNER, kind=5)
        assert "**added**" in saved["data"]["content"]

        modal = await open_modal(bot)
        boxes = [label["component"]["value"] for label in modal["components"]]
        assert boxes == ["Yay {user} in {server}", "Late {name}"]

        saved = await bot.discord.interact(label_rows(modal, "", ""), fake.OWNER, kind=5)
        assert "**added**" not in saved["data"]["content"]
        modal = await open_modal(bot)
        assert [box["component"].get("value", "") for box in modal["components"]] == ["", ""]
        assert await bot.ctrl_c() == 0
        assert "Traceback" not in bot.output, bot.output


async def test_preview_embed_and_popup_permissions(database):
    async with RunningBot(database) as bot:
        assert "Manage Server" in await bot.setting("message", user=fake.OTHER)
        assert "Manage Server" in await bot.command("preview")
        assert "Manage Server" in await bot.setting("color", user=fake.OTHER)

        await bot.choose_channel(fake.CHANNEL)
        color = option("color", "#123456")
        assert "#123456" in await bot.setting("color", color)

        data = {"name": "birthday", "options": [{"name": "preview", "type": 1, "options": []}]}
        preview = (await bot.discord.interact(data, fake.OWNER))["data"]
        assert preview["flags"] & 64
        assert preview["embeds"][0]["color"] == 0x123456
        assert preview["allowed_mentions"] == {"parse": [], "replied_user": False} or (
            preview["allowed_mentions"]["parse"] == []
        )
        for _ in range(50):
            if bot.discord.followups:
                break
            await asyncio.sleep(0.1)
        assert bot.discord.followups[0]["flags"] & 64
        assert bot.discord.posts == []
        assert await bot.ctrl_c() == 0
        assert "Traceback" not in bot.output, bot.output


async def test_role_command(database):
    async with RunningBot(database) as bot:

        async def choose(role_id, user=fake.OWNER):
            found = next(r for r in fake.guild_data()["roles"] if r["id"] == role_id)
            resolved = {"roles": {role_id: found}}
            return await bot.setting(
                "role", option("role", role_id, 8), user=user, resolved=resolved
            )

        assert "Manage Server and Manage Roles" in await choose(fake.PARTY, user=fake.OTHER)
        assert "Administrator" in await choose(fake.ADMIN_ROLE)
        assert "integration" in await choose(fake.BOT_ROLE)
        assert "will be given" in await choose(fake.PARTY)
        assert "off" in await bot.setting("role", option("off", True, 5))
        assert await bot.ctrl_c() == 0
        assert "Traceback" not in bot.output, bot.output


async def test_custom_embed_is_announced_and_role_given_once(database):
    await seed(database)
    store = await BirthdayStore.open(database)
    await store.set_messages(int(fake.GUILD), "Party for {user} in {server}", None)
    await store.set_embed(int(fake.GUILD), 0x654321)
    await store.set_role(int(fake.GUILD), int(fake.PARTY))
    await store.close()

    async with RunningBot(database) as bot:
        await bot.wait_for_posts(1)
        post = bot.discord.posts[0]
        assert post["content"] == f"<@{fake.OTHER}>"
        assert "テスト 🎂" in post["embeds"][0]["description"]
        assert post["embeds"][0]["color"] == 0x654321
        assert [str(user) for user in post["allowed_mentions"]["users"]] == [fake.OTHER]
        for _ in range(50):
            if bot.discord.roles.get(fake.OTHER):
                break
            await asyncio.sleep(0.1)
        assert bot.discord.roles[fake.OTHER] == {fake.PARTY}
        await asyncio.sleep(0.5)
        assert await bot.ctrl_c() == 0

    async with RunningBot(database) as bot:
        await asyncio.sleep(1)
        assert bot.discord.roles.get(fake.OTHER, set()) == set(), "it was given a second time"
        assert await bot.ctrl_c() == 0


async def test_overdue_role_is_removed_on_startup(database):
    store = await BirthdayStore.open(database)
    grant = RoleGrant(int(fake.GUILD), int(fake.OTHER), int(fake.PARTY))
    await store.record_role(grant, confirmed=True)
    await store.close()

    bot = RunningBot(database)
    bot.discord.roles[fake.OTHER] = {fake.PARTY}
    async with bot:
        for _ in range(50):
            if not bot.discord.roles[fake.OTHER]:
                break
            await asyncio.sleep(0.1)
        assert bot.discord.roles[fake.OTHER] == set()
        assert await bot.ctrl_c() == 0


async def test_bot_upgrades_an_old_database(database):
    from test_migrations import VERSION_0

    with closing(sqlite3.connect(database)) as db:
        db.executescript(VERSION_0)
    async with RunningBot(database) as bot:
        assert "haven't saved" in await bot.command("show")
        assert "Backed up" in bot.output
        assert await bot.ctrl_c() == 0
    assert len(list(database.parent.glob("*.db.bak"))) == 1


async def test_purge_by_typed_id_through_discord(database):
    gone = "123456789012345678"  # Someone who left, so Discord's picker can't offer them.
    await seed(database, user=gone)
    async with RunningBot(database) as bot:
        purge = next(
            o for o in {c["name"]: c for c in bot.discord.commands}["birthday"]["options"]
            if o["name"] == "purge"
        )
        types = {o["name"]: (o["type"], o.get("required", False)) for o in purge["options"]}
        assert types == {"user": (6, False), "user_id": (3, False)}  # User picker; plain text.

        assert "Manage Server" in await bot.command("purge", option("user_id", gone))
        assert "Erased" in await bot.command("purge", option("user_id", gone), user=fake.OWNER)
        assert "Nothing is saved" in await bot.command(
            "purge", option("user_id", gone), user=fake.OWNER
        )
        assert "isn't a user ID" in await bot.command(
            "purge", option("user_id", "not an id"), user=fake.OWNER
        )


PICTURE = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4


async def seed_picture(database, allowed=True):
    store = await BirthdayStore.open(database)
    await store.set_embed(int(fake.GUILD), 0x123456, allowed)
    await put_picture(store, int(fake.GUILD), int(fake.OTHER), "birthday.png", PICTURE)
    await store.close()


async def test_a_members_picture_is_attached_to_their_announcement(database):
    await seed(database)
    await seed_picture(database)

    async with RunningBot(database) as bot:
        await bot.wait_for_posts(1)
        embed = bot.discord.posts[0]["embeds"][0]
        assert embed["image"]["url"] == "attachment://birthday.png"
        assert embed["color"] == 0x123456
        assert bot.discord.uploads[0] == {"birthday.png": PICTURE}
        assert await bot.ctrl_c() == 0


async def test_pictures_are_not_posted_where_the_server_has_not_allowed_them(database):
    await seed(database)
    await seed_picture(database, allowed=False)

    async with RunningBot(database) as bot:
        await bot.wait_for_posts(1)
        assert "image" not in bot.discord.posts[0]["embeds"][0]
        assert bot.discord.uploads[0] == {}
        assert await bot.ctrl_c() == 0


async def test_adding_a_picture_with_the_command(database):
    await seed(database)
    async with RunningBot(database) as bot:
        await bot.wait_for_posts(1)  # The seeded birthday, as plain text.
        bot.discord.files["pic.png"] = PICTURE
        address = f"http://{bot.discord.address}/files/pic.png"
        info = {
            "id": "777", "filename": "pic.png", "size": len(PICTURE),
            "content_type": "image/png", "url": address, "proxy_url": address,
        }
        resolved = {"attachments": {"777": info}}
        file = option("file", "777", 11)

        assert "hasn't turned on" in await bot.command("picture", file, resolved=resolved)

        allow = option("pictures", True, 5)
        assert "/birthday picture" in await bot.setting("pictures", allow)
        assert "PNG picture" in await bot.command("picture", file, resolved=resolved)
        assert await bot.ctrl_c() == 0

    store = await BirthdayStore.open(database)
    try:
        saved = await store.get_picture(int(fake.GUILD), int(fake.OTHER))
        assert saved == ("birthday.png", PICTURE)
    finally:
        await store.close()
