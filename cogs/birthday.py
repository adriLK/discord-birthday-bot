"""The /birthday commands and the task that posts announcements."""

import asyncio
import calendar
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from birthdays import dates, zones
from birthdays.store import Birthday, BirthdayStore, Server

logger = logging.getLogger("discord_bot.birthday")

# Every zone's offset is a multiple of 15 minutes, so this catches every midnight.
QUARTER_HOURS = [time(h, m, tzinfo=UTC) for h in range(24) for m in (0, 15, 30, 45)]

USE_SERVER_ZONE = "default"
MAX_CHOICES = 25  # Discord's limit.
UPCOMING_SHOWN = 10
UPCOMING_LOOKUPS = 100  # Caps the API calls when many members have left.

MONTHS = [app_commands.Choice(name=calendar.month_name[m], value=m) for m in range(1, 13)]


async def server_zone_choices(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    now = dates.utcnow()
    return [
        app_commands.Choice(name=zones.label(name, now), value=name)
        for name in zones.search(current, MAX_CHOICES)
    ]


async def user_zone_choices(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    choices = await server_zone_choices(interaction, current)
    if current.strip().lower() in "server default":
        default = app_commands.Choice(name="Server default", value=USE_SERVER_ZONE)
        choices = [default, *choices][:MAX_CHOICES]
    return choices


async def reply(interaction: discord.Interaction, text: str) -> None:
    await interaction.response.send_message(text, ephemeral=True)


@app_commands.guild_only()
class BirthdayCog(
    commands.GroupCog,
    group_name="birthday",
    group_description="Birthdays and their announcements.",
):
    def __init__(
        self,
        bot: commands.Bot,
        store: BirthdayStore,
        clock: Callable[[], datetime] = dates.utcnow,
    ) -> None:
        self.bot = bot
        self.store = store
        self.clock = clock
        self._sending = asyncio.Lock()
        self._closing = False

    async def cog_load(self) -> None:
        self.announcer.start()

    async def cog_unload(self) -> None:
        self._closing = True
        # Let a message that is mid-send finish, so its record stays accurate.
        async with self._sending:
            self.announcer.cancel()

    # Commands for everyone

    @app_commands.command(name="set", description="Save or change your birthday.")
    @app_commands.describe(
        month="The month you were born in",
        day="The day of the month",
        timezone="Only needed if yours differs from the server's. Type a city to search.",
    )
    @app_commands.choices(month=MONTHS)
    @app_commands.autocomplete(timezone=user_zone_choices)
    async def set_birthday(
        self,
        interaction: discord.Interaction,
        month: app_commands.Choice[int],
        day: app_commands.Range[int, 1, 31],
        timezone: str | None = None,
    ) -> None:
        if not dates.is_valid(month.value, day):
            name = calendar.month_name[month.value]
            await reply(interaction, f"{name} doesn't have a day {day}.")
            return

        guild_id, user_id = interaction.guild_id, interaction.user.id
        existing = await self.store.get(guild_id, user_id)

        override = existing.timezone if existing else None
        if timezone is not None:
            if timezone.strip().lower() in (USE_SERVER_ZONE, "server default"):
                override = None
            elif (override := zones.canonical(timezone)) is None:
                await reply(
                    interaction,
                    "I don't know that time zone. Type a nearby major city and pick from the list.",
                )
                return

        now = self.clock()
        unchanged_date = existing and (existing.month, existing.day) == (month.value, day)
        # Saving the same date again must not cancel an announcement that is still due.
        set_at = existing.set_at if unchanged_date else now
        birthday = Birthday(guild_id, user_id, month.value, day, override, set_at)
        await self.store.save(birthday)

        server = await self.store.server(guild_id)
        zone = zones.resolve(override, server.timezone)
        source = "your setting" if override else "the server's default"
        lines = [
            f"Saved **{dates.format_day(month.value, day)}**, using **{zone.key}** ({source})."
        ]
        if (month.value, day) == (2, 29):
            lines.append("In non-leap years it's celebrated on February 28.")
        today = now.astimezone(zone).date()
        upcoming = dates.next_occurrence(month.value, day, today)
        if server.channel_id is None:
            lines.append("Announcements are off until an admin runs `/birthday channel`.")
        elif await self.store.was_announced(birthday, upcoming):
            lines.append(
                f"You were already announced for {upcoming.year}, so it won't repeat "
                f"until {upcoming.year + 1}."
            )
        elif upcoming == today:
            lines.append("That's today! I'll announce it within 15 minutes.")
        await reply(interaction, "\n".join(lines))

    @app_commands.command(name="show", description="Show a birthday.")
    @app_commands.describe(user="Whose birthday to show. Yours if left empty.")
    async def show(
        self, interaction: discord.Interaction, user: discord.User | None = None
    ) -> None:
        target = user or interaction.user
        is_self = target.id == interaction.user.id
        birthday = await self.store.get(interaction.guild_id, target.id)
        if birthday is None:
            if is_self:
                await reply(interaction, "You haven't saved one. Use `/birthday set`.")
            else:
                await reply(interaction, f"{target.mention} hasn't saved a birthday.")
            return

        day = f"**{dates.format_day(birthday.month, birthday.day)}**"
        if not is_self:
            # Someone's time zone hints at where they live, so only they see it.
            await reply(interaction, f"{target.mention}'s birthday is {day}.")
            return
        server = await self.store.server(interaction.guild_id)
        zone = zones.resolve(birthday.timezone, server.timezone)
        source = "your setting" if birthday.timezone else "the server's default"
        await reply(interaction, f"Your birthday is {day}, using **{zone.key}** ({source}).")

    @app_commands.command(name="remove", description="Delete your birthday.")
    async def remove(self, interaction: discord.Interaction) -> None:
        if await self.store.remove(interaction.guild_id, interaction.user.id):
            await reply(interaction, "Deleted your birthday and time zone.")
        else:
            await reply(interaction, "You don't have a birthday saved here.")

    @app_commands.command(name="upcoming", description="List the next birthdays.")
    async def upcoming(self, interaction: discord.Interaction) -> None:
        # Looking up members can take longer than Discord's 3-second limit.
        await interaction.response.defer(ephemeral=True, thinking=True)

        server = await self.store.server(interaction.guild_id)
        now = self.clock()
        entries = []
        for birthday in await self.store.in_server(interaction.guild_id):
            zone = zones.resolve(birthday.timezone, server.timezone)
            today = now.astimezone(zone).date()
            next_day = dates.next_occurrence(birthday.month, birthday.day, today)
            entries.append(((next_day - today).days, birthday.user_id, birthday))
        entries.sort(key=lambda entry: entry[:2])

        lines = []
        for days, user_id, birthday in entries[:UPCOMING_LOOKUPS]:
            try:
                await interaction.guild.fetch_member(user_id)
            except discord.NotFound:
                continue  # They left the server.
            when = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
            day = dates.format_day(birthday.month, birthday.day)
            lines.append(f"<@{user_id}>: **{day}** ({when})")
            if len(lines) == UPCOMING_SHOWN:
                break

        if lines:
            text = "\n".join(lines)
        elif len(entries) > UPCOMING_LOOKUPS:
            text = f"None of the next {UPCOMING_LOOKUPS} birthdays are of current members."
        else:
            text = "No birthdays saved yet. Use `/birthday set`."
        await interaction.followup.send(text, ephemeral=True)

    # Commands for admins. Discord can't hide individual subcommands, so these are
    # visible to everyone and the permission is checked when they run.

    @app_commands.command(
        name="channel", description="Admin: choose where birthdays are announced."
    )
    @app_commands.describe(channel="The channel to post in")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def set_channel(
        self, interaction: discord.Interaction, channel: discord.TextChannel
    ) -> None:
        allowed = channel.permissions_for(interaction.guild.me)
        if not (allowed.view_channel and allowed.send_messages):
            await reply(
                interaction,
                f"I can't post in {channel.mention}. "
                "Give me View Channel and Send Messages there, then run this again.",
            )
            return
        await self.store.set_channel(interaction.guild_id, channel.id)
        await reply(interaction, f"Birthdays will be announced in {channel.mention}.")

    @app_commands.command(
        name="timezone", description="Admin: set the server's default time zone."
    )
    @app_commands.describe(timezone="Type a city to search")
    @app_commands.autocomplete(timezone=server_zone_choices)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def set_timezone(self, interaction: discord.Interaction, timezone: str) -> None:
        name = zones.canonical(timezone)
        if name is None:
            await reply(
                interaction,
                "I don't know that time zone. Type a major city and pick from the list.",
            )
            return
        await self.store.set_timezone(interaction.guild_id, name)
        await reply(
            interaction,
            f"The server's time zone is now **{name}**. "
            "Members who chose their own keep it.",
        )

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            text = "You need the Manage Server permission to do that."
        else:
            logger.error("A /birthday command failed", exc_info=error)
            text = "Something went wrong. Please try again."
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await reply(interaction, text)

    # Announcements

    @tasks.loop(time=QUARTER_HOURS)
    async def announcer(self) -> None:
        await self.check_safely()

    @announcer.before_loop
    async def before_announcer(self) -> None:
        await self.bot.wait_until_ready()
        # A timed loop waits for its first slot, so catch up straight away.
        await self.check_safely()

    async def check_safely(self) -> None:
        try:
            await self.check_birthdays()
        except Exception:
            # An exception that escapes would stop the loop until the next restart.
            logger.exception("Birthday check failed; retrying in 15 minutes")

    async def check_birthdays(self) -> None:
        now = self.clock()
        for server, birthday in await self.store.announceable():
            try:
                zone = zones.resolve(birthday.timezone, server.timezone)
                day = dates.due_occurrence(
                    birthday.month, birthday.day, zone, birthday.set_at, now
                )
                if day and not await self.store.was_announced(birthday, day):
                    late = day < now.astimezone(zone).date()
                    await self.announce(server, birthday, day, late)
            except Exception:
                logger.exception(
                    "Couldn't announce user %d in server %d",
                    birthday.user_id,
                    birthday.guild_id,
                )

    async def announce(self, server: Server, birthday: Birthday, day: date, late: bool) -> None:
        guild = self.bot.get_guild(server.guild_id)
        if guild is None or guild.unavailable:
            return
        channel = guild.get_channel(server.channel_id)
        if channel is None:
            logger.warning("Birthday channel in server %d no longer exists", guild.id)
            return
        try:
            member = await guild.fetch_member(birthday.user_id)
        except discord.NotFound:
            return  # They left the server.

        async with self._sending:
            # The lookups and earlier sends take time, and either may have changed.
            if await self.store.get(guild.id, birthday.user_id) != birthday:
                return
            if await self.store.server(guild.id) != server:
                return
            # Claim before sending, so two checks can never post the same birthday.
            if self._closing or not await self.store.claim(birthday, day):
                return
            greeting = "Happy belated birthday" if late else "Happy birthday"
            try:
                await channel.send(
                    f"🎂 {greeting}, {member.mention}!",
                    allowed_mentions=discord.AllowedMentions(
                        everyone=False, roles=False, users=[member]
                    ),
                )
            except Exception:
                await self.store.release(birthday, day)
                raise


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(BirthdayCog(bot, bot.store))
