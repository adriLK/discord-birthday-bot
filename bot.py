"""
Copyright © Krypton 2019-Present - https://github.com/kkrypt0nn (https://krypton.ninja)
Description:
🐍 A simple template to start to code your own and personalized Discord bot in Python

Version: 6.6.0
Template: https://github.com/kkrypt0nn/Python-Discord-Bot-Template
Modified: Reduced to a minimal bot, then extended with birthday announcements.
"""

import logging
import os
from pathlib import Path

import discord
from discord.ext import commands
from dotenv import load_dotenv

from birthdays.store import BirthdayStore

logger = logging.getLogger("discord_bot")

DATABASE_PATH = Path(__file__).with_name("birthdays.db")


class DiscordBot(commands.Bot):
    def __init__(self, database_path: Path = DATABASE_PATH) -> None:
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=discord.Intents(guilds=True),
            help_command=None,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.database_path = database_path
        self.store: BirthdayStore | None = None

    async def setup_hook(self) -> None:
        """Runs once, after logging in and before connecting to the gateway."""
        self.store = await BirthdayStore.open(self.database_path)
        await self.load_extension("cogs.template")
        await self.load_extension("cogs.birthday")
        synced = await self.tree.sync()
        logger.info("Synced %d slash command(s)", len(synced))

    async def close(self) -> None:
        try:
            await super().close()  # Unloads the cogs, which may still use the store.
        finally:
            if self.store is not None:
                await self.store.close()  # Left open, it keeps the process alive.

    async def on_ready(self) -> None:
        logger.info("Ready as %s in %d server(s)", self.user, len(self.guilds))


def main() -> None:
    load_dotenv(Path(__file__).with_name(".env"))
    token = os.getenv("TOKEN")
    if not token:
        raise SystemExit("TOKEN is not set. Copy .env.example to .env and add it.")

    DiscordBot().run(token, root_logger=True)


if __name__ == "__main__":
    main()
