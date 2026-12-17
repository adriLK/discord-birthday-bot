"""The real bot in a subprocess, talking to a fake Discord on localhost."""

import asyncio
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import fake_discord as fake
from birthdays.store import Birthday, BirthdayStore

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

    async def choose_channel(self, channel_id, user=fake.OWNER) -> str:
        info = fake.channel(channel_id) | {"permissions": str(fake.ALL_PERMISSIONS)}
        return await self.command(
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
        assert set(commands) == {"test", "birthday"}

        group = commands["birthday"]
        assert group["dm_permission"] is False or group["contexts"] == [0]
        names = {o["name"] for o in group["options"]}
        assert names == {"set", "show", "remove", "upcoming", "channel", "timezone"}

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
        assert await bot.ctrl_c() == 0


async def test_every_command(database):
    async with RunningBot(database) as bot:
        assert "Manage Server" in await bot.choose_channel(fake.CHANNEL, user=fake.OTHER)
        zone = option("timezone", "Asia/Tokyo")
        assert "Manage Server" in await bot.command("timezone", zone, user=fake.OTHER)

        assert "can't post" in await bot.choose_channel(fake.PRIVATE)
        assert "will be announced" in await bot.choose_channel(fake.CHANNEL)
        assert "Asia/Tokyo" in await bot.command("timezone", zone, user=fake.OWNER)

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


@pytest.mark.parametrize("command", ["set", "timezone"])
async def test_autocomplete(database, command):
    async with RunningBot(database) as bot:
        typed = option("timezone", "toky") | {"focused": True}
        data = {
            "name": "birthday",
            "options": [{"name": command, "type": 1, "options": [typed]}],
        }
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
        assert f"<@{fake.OTHER}>" in post["content"]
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
        assert "belated" in bot.discord.posts[0]["content"]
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
