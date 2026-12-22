"""The /packs commands: which birthday packs a server has on."""

import logging
import math
import random
from datetime import date

import discord
from discord import app_commands
from discord.ext import commands

from cogs.birthday import MAX_CHOICES, reply
from cogs.settings import missing_text
from scripts import dates, messages, posts
from scripts.packs import Entry, Pack
from scripts.store import BirthdayStore, Server
from scripts.text import t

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
    group_description=t("packs.command.group"),
):
    def __init__(
        self,
        bot: commands.Bot,
        store: BirthdayStore,
        packs: dict[str, Pack],
        clock=discord.utils.utcnow,
    ) -> None:
        self.bot = bot
        self.store = store
        self.packs = packs
        self.clock = clock

    @app_commands.command(name="list", description=t("packs.list.command.description"))
    async def list_packs(self, interaction: discord.Interaction) -> None:
        enabled = await self.store.enabled_packs(interaction.guild_id)
        use_server = await self.store.server_zone_packs(interaction.guild_id)
        lines = []
        for pack in self.packs.values():
            state = t("packs.list.on" if pack.id in enabled else "packs.list.off")
            about = ""
            if pack.description:
                about = t("packs.list.about", description=messages.plain(pack.description))
            if pack.timezone:
                zone = t("packs.list.server_zone") if pack.id in use_server else pack.timezone
                state = t("packs.list.with_zone", state=state, zone=zone)
            lines.append(
                t(
                    "packs.list.line",
                    name=messages.plain(pack.name),
                    id=pack.id,
                    count=len(pack.entries),
                    state=state,
                    about=about,
                )
            )
        lines += [
            t("packs.list.missing_file", id=pack_id)
            for pack_id in enabled
            if pack_id not in self.packs
        ]
        text = "\n".join(lines) or t("packs.list.empty")
        await reply(interaction, text[: messages.POST_LIMIT])

    @app_commands.command(name="enable", description=t("packs.enable.command.description"))
    @app_commands.describe(pack=t("packs.enable.command.pack"))
    async def enable(self, interaction: discord.Interaction, pack: str) -> None:
        if not interaction.permissions.manage_guild:
            await reply(interaction, missing_text(["manage_guild"]))
            return
        chosen = self.packs.get(pack)
        if chosen is None:
            await reply(interaction, t("packs.enable.unknown"))
            return
        guild = interaction.guild
        name = messages.plain(chosen.name)
        if not await self.store.enable_pack(guild.id, chosen.id, discord.utils.utcnow()):
            await reply(interaction, t("packs.enable.already", pack=name))
            return
        server = await self.store.server(guild.id)
        channel = guild.get_channel(server.channel_id) if server.channel_id else None
        lines = [t("packs.enable.done", pack=name)]
        if chosen.timezone:
            lines.append(t("packs.enable.zone_note", pack_zone=chosen.timezone))
        lines += posts.problems(server, guild, channel)
        await reply(interaction, "\n".join(lines))

    @app_commands.command(name="disable", description=t("packs.disable.command.description"))
    @app_commands.describe(pack=t("packs.disable.command.pack"))
    async def disable(self, interaction: discord.Interaction, pack: str) -> None:
        if not interaction.permissions.manage_guild:
            await reply(interaction, missing_text(["manage_guild"]))
            return
        if await self.store.disable_pack(interaction.guild_id, pack):
            await reply(interaction, t("packs.disable.done", id=pack))
        else:
            await reply(interaction, t("packs.disable.not_on"))

    @app_commands.command(name="timezone", description=t("packs.timezone.command.description"))
    @app_commands.describe(
        pack=t("packs.timezone.command.pack"),
        use=t("packs.timezone.command.use"),
    )
    @app_commands.choices(
        use=[
            app_commands.Choice(name=t("packs.timezone.command.choice_pack"), value="pack"),
            app_commands.Choice(name=t("packs.timezone.command.choice_server"), value="server"),
        ]
    )
    async def timezone(
        self, interaction: discord.Interaction, pack: str, use: str | None = None
    ) -> None:
        if not interaction.permissions.manage_guild:
            await reply(interaction, missing_text(["manage_guild"]))
            return
        chosen = self.packs.get(pack)
        guild_id = interaction.guild_id
        if chosen is None or pack not in await self.store.enabled_packs(guild_id):
            await reply(interaction, t("packs.disable.not_on"))
            return
        name = messages.plain(chosen.name)
        if not chosen.timezone:
            text = t("packs.timezone.no_own_zone", pack=name)
            await reply(interaction, text)
            return
        if use is not None:
            await self.store.set_pack_zone(guild_id, pack, use == "server")
        server = await self.store.server(guild_id)
        use_server = pack in await self.store.server_zone_packs(guild_id)
        key = "packs.timezone.uses_server" if use_server else "packs.timezone.uses_own"
        zone = chosen.zone(server.timezone, use_server).key
        await reply(interaction, t(key, pack=name, zone=zone))

    @app_commands.command(name="preview", description=t("packs.preview.command.description"))
    @app_commands.describe(
        pack=t("packs.preview.command.pack"),
        show=t("packs.preview.command.show"),
        page=t("packs.preview.command.page"),
    )
    @app_commands.choices(
        show=[
            app_commands.Choice(name=t("packs.preview.command.choice_random"), value="random"),
            app_commands.Choice(name=t("packs.preview.command.choice_next"), value="next"),
        ]
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def preview(
        self,
        interaction: discord.Interaction,
        pack: str,
        show: str = "random",
        page: app_commands.Range[int, 1] | None = None,
    ) -> None:
        chosen = self.packs.get(pack)
        if chosen is None:
            await reply(interaction, t("packs.enable.unknown"))
            return
        guild = interaction.guild
        server = await self.store.server(guild.id)
        channel = guild.get_channel(server.channel_id) if server.channel_id else None
        if page is None:
            make = self.next_post if show == "next" else self.random_post
            post, notes = await make(server, guild, channel, chosen)
        else:
            pages = math.ceil(len(chosen.entries) / posts.PACK_POST_SIZE)
            if page > pages:
                await reply(interaction, t("packs.preview.too_far", pages=pages))
                return
            post, notes = self.page_post(server, guild, chosen, page, pages)
        await interaction.response.send_message(
            **post, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )
        notes += posts.problems(server, guild, channel)
        await interaction.followup.send("\n".join(notes), ephemeral=True)

    async def random_post(
        self,
        server: Server,
        guild: discord.Guild,
        channel: discord.abc.GuildChannel | None,
        pack: Pack,
    ) -> tuple[dict, list[str]]:
        """One entry picked at random, as it will look on its next birthday."""
        today = await self.today(server, pack)
        entry = random.choice(pack.entries)
        day = dates.next_occurrence(entry.month, entry.day, today)
        post = posts.build_pack(server, guild, channel, [(pack, entry)], belated=False, day=day)
        return post, [t("packs.preview.random_note")]

    async def next_post(
        self,
        server: Server,
        guild: discord.Guild,
        channel: discord.abc.GuildChannel | None,
        pack: Pack,
    ) -> tuple[dict, list[str]]:
        """The pack's next birthday, today included, with everyone who shares it."""
        today = await self.today(server, pack)
        days = [(dates.next_occurrence(e.month, e.day, today), e) for e in pack.entries]
        day = min(when for when, _ in days)
        due = [(pack, entry) for when, entry in days if when == day]
        shown = due[: posts.PACK_POST_SIZE]
        post = posts.build_pack(server, guild, channel, shown, belated=False, day=day)
        if day == today:
            when = t("packs.preview.when_today")
        else:
            when = t("packs.preview.when_date", date=dates.format_day(day.month, day.day))
        notes = [t("packs.preview.next_note", when=when)]
        if len(due) > len(shown):
            notes.append(t("packs.preview.more", count=len(due) - len(shown)))
        return post, notes

    async def today(self, server: Server, pack: Pack) -> date:
        use_server = pack.id in await self.store.server_zone_packs(server.guild_id)
        return self.clock().astimezone(pack.zone(server.timezone, use_server)).date()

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
        post["content"] = t(
            "packs.preview.page_title", pack=messages.plain(pack.name), page=page, pages=pages
        )
        for embed, (_, entry) in zip(post["embeds"], shown):
            born = dates.format_day(entry.month, entry.day)
            if entry.year is not None:
                born = t("packs.preview.born", date=born, year=entry.year)
            # The name, date, year, pronoun, birthplace and town, so that they can all be checked.
            embed.title = messages.plain(entry.name)
            birth_region = messages.plain(entry.birth_region) if entry.birth_region else None
            birthplace = messages.plain(entry.birthplace) if entry.birthplace else None
            embed.description = " · ".join(filter(None, (born, entry.pronoun, birthplace, birth_region)))
        missing = sum(1 for _, entry in shown if not entry.image_url)
        notes = [t("packs.preview.broken_pictures")]
        if missing:
            notes.append(t("packs.preview.no_link", count=missing))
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

    @timezone.autocomplete("pack")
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
            logger.error(t("terminal.announce.command_failed", command="packs"), exc_info=error)
            text = t("common.error")
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await reply(interaction, text)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PacksCog(bot, bot.store, bot.packs))
