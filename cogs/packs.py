"""The /packs commands: which birthday packs a server has on."""

import logging
import math
import random

import discord
from discord import app_commands
from discord.ext import commands

from cogs.birthday import MAX_CHOICES, reply
from cogs.settings import missing_text
from scripts import dates, messages, posts, zones
from scripts.packs import Entry, Pack
from scripts.store import BirthdayStore, Server

logger = logging.getLogger("discord_bot.packs")


def matching(
    options: list[tuple[str, str]], current: str
) -> list[app_commands.Choice[str]]:
    """Autocomplete choices from (name, ID) pairs that contain what was typed."""
    text = current.strip().lower()
    return [
        app_commands.Choice(name=name, value=value)
        for name, value in options
        if text in name.lower() or text in value
    ][:MAX_CHOICES]


@app_commands.guild_only()
class PacksCog(
    commands.GroupCog,
    group_name="packs",
    group_description="Birthday packs: characters, famous people and more.",
):
    def __init__(
        self, bot: commands.Bot, store: BirthdayStore, packs: dict[str, Pack]
    ) -> None:
        self.bot = bot
        self.store = store
        self.packs = packs

    @app_commands.command(name="list", description="List the birthday packs and which are on.")
    async def list_packs(self, interaction: discord.Interaction) -> None:
        enabled = await self.store.enabled_packs(interaction.guild_id)
        lines = []
        for pack in self.packs.values():
            state = "**on**" if pack.id in enabled else "off"
            about = f": {messages.plain(pack.description)}" if pack.description else ""
            lines.append(
                f"{messages.plain(pack.name)} (`{pack.id}`, {len(pack.entries)}), {state}{about}"
            )
        lines += [
            f"`{pack_id}`, **on**, but its file is missing"
            for pack_id in enabled
            if pack_id not in self.packs
        ]
        text = "\n".join(lines) or "There are no birthday packs. Whoever runs the bot can add them."
        await reply(interaction, text[: messages.POST_LIMIT])

    @app_commands.command(name="enable", description="Admin: announce a pack's birthdays here.")
    @app_commands.describe(pack="Which pack")
    async def enable(self, interaction: discord.Interaction, pack: str) -> None:
        if not interaction.permissions.manage_guild:
            await reply(interaction, missing_text(["manage_guild"]))
            return
        chosen = self.packs.get(pack)
        if chosen is None:
            await reply(interaction, "There is no pack by that name. Pick one from the list.")
            return
        guild = interaction.guild
        name = messages.plain(chosen.name)
        if not await self.store.enable_pack(guild.id, chosen.id, discord.utils.utcnow()):
            await reply(interaction, f"**{name}** is already on.")
            return
        server = await self.store.server(guild.id)
        channel = guild.get_channel(server.channel_id) if server.channel_id else None
        lines = [f"**{name}** is on. Its birthdays are announced from today."]
        lines += posts.problems(server, guild, channel)
        await reply(interaction, "\n".join(lines))

    @app_commands.command(name="disable", description="Admin: stop announcing a pack here.")
    @app_commands.describe(pack="Which pack")
    async def disable(self, interaction: discord.Interaction, pack: str) -> None:
        if not interaction.permissions.manage_guild:
            await reply(interaction, missing_text(["manage_guild"]))
            return
        if await self.store.disable_pack(interaction.guild_id, pack):
            await reply(interaction, f"Turned off `{pack}`.")
        else:
            await reply(interaction, "That pack isn't on. Pick one from the list.")

    @app_commands.command(name="preview", description="Admin: privately see a pack's posts.")
    @app_commands.describe(
        pack="Which pack. It doesn't have to be on.",
        page="Leave empty for a random entry, or go through everyone to check pictures",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def preview(
        self,
        interaction: discord.Interaction,
        pack: str,
        page: app_commands.Range[int, 1] | None = None,
    ) -> None:
        chosen = self.packs.get(pack)
        if chosen is None:
            await reply(interaction, "There is no pack by that name. Pick one from the list.")
            return
        guild = interaction.guild
        server = await self.store.server(guild.id)
        channel = guild.get_channel(server.channel_id) if server.channel_id else None
        if page is None:
            post, notes = self.random_post(server, guild, channel, chosen)
        else:
            pages = math.ceil(len(chosen.entries) / posts.PACK_POST_SIZE)
            if page > pages:
                await reply(interaction, f"That pack only has {pages} page(s).")
                return
            post, notes = self.page_post(server, guild, chosen, page, pages)
        await interaction.response.send_message(
            **post, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )
        notes += posts.problems(server, guild, channel)
        await interaction.followup.send("\n".join(notes), ephemeral=True)

    def random_post(
        self,
        server: Server,
        guild: discord.Guild,
        channel: discord.abc.GuildChannel | None,
        pack: Pack,
    ) -> tuple[dict, list[str]]:
        """One entry picked at random, as it will look on its next birthday."""
        today = discord.utils.utcnow().astimezone(zones.resolve(None, server.timezone)).date()
        entry = random.choice(pack.entries)
        day = dates.next_occurrence(entry.month, entry.day, today)
        post = posts.build_pack(server, guild, channel, [(pack, entry)], belated=False, day=day)
        return post, ["That's a preview of a random entry. Nothing was recorded."]

    def page_post(
        self, server: Server, guild: discord.Guild, pack: Pack, page: int, pages: int
    ) -> tuple[dict, list[str]]:
        """Ten of the pack's cards in calendar order, each with its date."""
        size = posts.PACK_POST_SIZE
        entries = sorted(pack.entries, key=lambda e: (e.month, e.day, e.name))
        shown = [(pack, entry) for entry in entries[(page - 1) * size : page * size]]
        # Always cards: this is for checking pictures, not how a post will look.
        first = shown[0][1]
        post = posts.build_pack(
            server, guild, None, shown, belated=False, day=dates.occurrence(first.month, first.day, 2000)
        )
        post["content"] = f"{messages.plain(pack.name)}, page {page} of {pages}"
        for embed, (_, entry) in zip(post["embeds"], shown):
            born = dates.format_day(entry.month, entry.day)
            if entry.year is not None:
                born += f", {entry.year}"
            # The name, date, year, pronoun, farm and place, so that they can all be checked.
            embed.title = messages.plain(entry.name)
            location = messages.plain(entry.location) if entry.location else None
            farm = messages.plain(entry.farm) if entry.farm else None
            embed.description = " · ".join(filter(None, (born, entry.pronoun, farm, location)))
        missing = sum(1 for _, entry in shown if not entry.image_url)
        notes = ["An empty space where a picture should be means its link doesn't work."]
        if missing:
            notes.append(f"{missing} on this page have no picture link.")
        return post, notes

    @preview.autocomplete("pack")
    async def any_choices(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        return matching([(p.name, p.id) for p in self.packs.values()], current)

    @enable.autocomplete("pack")
    async def off_choices(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        enabled = await self.store.enabled_packs(interaction.guild_id)
        return matching(
            [(p.name, p.id) for p in self.packs.values() if p.id not in enabled], current
        )

    @disable.autocomplete("pack")
    async def on_choices(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        enabled = await self.store.enabled_packs(interaction.guild_id)
        # A pack whose file has gone is still listed, so that it can be turned off.
        return matching(
            [(self.packs[i].name if i in self.packs else i, i) for i in enabled], current
        )

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            text = missing_text(error.missing_permissions)
        else:
            logger.error("A /packs command failed", exc_info=error)
            text = "Something went wrong. Please try again."
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await reply(interaction, text)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PacksCog(bot, bot.store, bot.packs))
