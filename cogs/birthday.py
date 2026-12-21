"""The /birthday commands and the task that posts announcements."""

import asyncio
import calendar
import logging
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from birthdays import dates, messages, posts, role_rules, storage, zones
from birthdays.config import Config
from birthdays.message_modal import MessageModal
from birthdays.role_manager import YIELD_EVERY, RoleManager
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


def parse_user_id(text: str) -> int | None:
    """A user ID, or a mention such as <@123>, as a number. None if it isn't one."""
    match = re.fullmatch(r"(?:<@!?)?(\d{17,20})>?", text.strip())
    value = int(match[1]) if match else None
    return value if value is not None and value < 2**63 else None


PERMISSION_NAMES = {"manage_guild": "Manage Server", "manage_roles": "Manage Roles"}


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
        config: Config | None = None,
    ) -> None:
        self.bot = bot
        self.store = store
        self.clock = clock
        self.config = config or Config()
        self._busy = asyncio.Lock()
        self._closing = False
        self.roles = RoleManager(bot, store, self._busy, lambda: self._closing)

    async def cog_load(self) -> None:
        self.announcer.start()

    async def cog_unload(self) -> None:
        self._closing = True
        # Let a message or role change that is underway finish, so its record is accurate.
        async with self._busy:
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

    @app_commands.command(name="picture", description="Add or change your birthday picture.")
    @app_commands.describe(file="PNG, JPEG, GIF or WebP, up to 2 MB. Leave empty to remove yours.")
    async def picture(
        self, interaction: discord.Interaction, file: discord.Attachment | None = None
    ) -> None:
        guild_id, user_id = interaction.guild_id, interaction.user.id
        if file is None:
            # Always allowed, so that people can take their picture back.
            if await self.store.remove_picture(guild_id, user_id):
                await storage.report(self.store, self.config)
                await reply(interaction, "Removed your birthday picture.")
            else:
                await reply(interaction, "You don't have a birthday picture saved here.")
            return

        server = await self.store.server(guild_id)
        if not server.pictures:
            await reply(
                interaction,
                "This server hasn't turned on birthday pictures. "
                "An admin can with `/birthday embed`.",
            )
            return
        if await self.store.get(guild_id, user_id) is None:
            await reply(interaction, "Save your birthday first with `/birthday set`.")
            return
        limit = messages.PICTURE_LIMIT // (1024 * 1024)
        if file.size > messages.PICTURE_LIMIT:
            await reply(interaction, f"That file is too big. The limit is {limit} MB.")
            return

        # Downloading can take longer than Discord's 3 seconds to answer.
        await interaction.response.defer(ephemeral=True)
        try:
            data = await file.read()
        except discord.HTTPException:
            await interaction.followup.send("I couldn't download that file. Try again.", ephemeral=True)
            return
        extension = messages.sniff_image(data)
        if extension is None or len(data) > messages.PICTURE_LIMIT:
            await interaction.followup.send(
                f"That isn't a {messages.PICTURE_KINDS} picture under {limit} MB.", ephemeral=True
            )
            return
        saved = await self.store.set_picture(
            guild_id, user_id, f"birthday.{extension}", data, self.config.picture_limit
        )
        await storage.report(self.store, self.config)
        if not saved:
            logger.warning("Refused a %d byte picture: there is no room for it", len(data))
            await interaction.followup.send(
                "There isn't enough storage space for your picture right now, so it wasn't "
                "saved. Try a smaller one, or ask whoever runs the bot to make more room.",
                ephemeral=True,
            )
            return
        lines = [f"Saved your {extension.upper()} picture. It will be in your birthday card."]
        if not server.embed:
            lines.append("Cards are off in this server, so it won't show unless an admin turns them on.")
        await interaction.followup.send("\n".join(lines), ephemeral=True)

    async def picture_for(self, server: Server, user_id: int) -> tuple[str, bytes] | None:
        """Pictures only appear in cards, and only where the server allows them."""
        if not (server.embed and server.pictures):
            return None
        return await self.store.get_picture(server.guild_id, user_id)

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
        lines = [f"Birthdays will be announced in {channel.mention}."]
        server = await self.store.server(interaction.guild_id)
        lines += posts.problems(server, interaction.guild, channel)
        await reply(interaction, "\n".join(lines))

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

    @app_commands.command(
        name="message", description="Admin: edit or reset the birthday messages."
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def edit_messages(self, interaction: discord.Interaction) -> None:
        server = await self.store.server(interaction.guild_id)
        await interaction.response.send_modal(MessageModal(self.store, server))

    @app_commands.command(name="preview", description="Admin: privately see the birthday post.")
    @app_commands.describe(belated="Show the message used when it's late")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def preview(self, interaction: discord.Interaction, belated: bool = False) -> None:
        guild = interaction.guild
        server = await self.store.server(guild.id)
        channel = guild.get_channel(server.channel_id) if server.channel_id else None
        picture = await self.picture_for(server, interaction.user.id)
        post = posts.build(
            server, guild, interaction.user, channel, belated=belated, picture=picture
        )
        await interaction.response.send_message(
            **post, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )
        notes = ["That's a preview. Nobody was pinged and nothing was recorded."]
        notes += posts.problems(server, guild, channel)
        await interaction.followup.send("\n".join(notes), ephemeral=True)

    @app_commands.command(
        name="embed", description="Admin: show announcements as a colored card."
    )
    @app_commands.describe(
        enabled="True for a card, False for plain text",
        color="A hex color such as #F47FFF. Keeps the current one if left empty.",
        pictures="Let members add their own picture to their card. Keeps the setting if empty.",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def set_embed(
        self,
        interaction: discord.Interaction,
        enabled: bool,
        color: str | None = None,
        pictures: bool | None = None,
    ) -> None:
        value = None
        if color is not None and (value := messages.parse_color(color)) is None:
            await reply(interaction, "That isn't a hex color. Use six digits, like `#F47FFF`.")
            return
        guild = interaction.guild
        await self.store.set_embed(guild.id, enabled, value, pictures)
        server = await self.store.server(guild.id)
        lines = [f"Announcements will be {'a colored card' if enabled else 'plain text'}."]
        if pictures:
            lines.append(
                "Members can add their own picture with `/birthday picture`. "
                "Use `/birthday purge` to remove someone's."
            )
        elif pictures is not None:
            lines.append("Members can't add pictures. Ones already saved are kept but not shown.")
        channel = guild.get_channel(server.channel_id) if server.channel_id else None
        lines += posts.problems(server, guild, channel)
        await reply(interaction, "\n".join(lines))

    @app_commands.command(
        name="purge", description="Admin: erase everything saved about a person."
    )
    @app_commands.describe(
        user="Pick a current member",
        user_id="For someone who has left: paste their user ID",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def purge(
        self,
        interaction: discord.Interaction,
        user: discord.User | None = None,
        user_id: str | None = None,
    ) -> None:
        if (user is None) == (user_id is None):
            await reply(interaction, "Give either `user` or `user_id`, not both or neither.")
            return
        if user is not None:
            target = user.id
        elif (target := parse_user_id(user_id)) is None:
            await reply(
                interaction,
                "That isn't a user ID. Turn on Developer Mode, right-click the person "
                "and choose Copy User ID. It is a number of 17 to 20 digits.",
            )
            return
        mention = f"<@{target}>"
        # Not under the lock: a post already being sent was claimed before this ran,
        # and nothing can claim a purged birthday because it no longer exists.
        if await self.store.purge(interaction.guild_id, target):
            await reply(
                interaction,
                f"Erased everything saved about {mention} in this server, including "
                "their announcement history. If they still have the birthday role, it "
                "will be taken back within 15 minutes.",
            )
        else:
            await reply(interaction, f"Nothing is saved about {mention} here.")

    # Manage Roles is required too. Otherwise someone with only Manage Server could
    # use the bot to hand out roles that they can't assign themselves.
    @app_commands.command(
        name="role",
        description="Admin: choose the birthday role, or leave empty to turn it off.",
    )
    @app_commands.describe(
        role="Given for the birthday, then removed. Leave empty to turn off."
    )
    @app_commands.checks.has_permissions(manage_guild=True, manage_roles=True)
    async def set_role(
        self, interaction: discord.Interaction, role: discord.Role | None = None
    ) -> None:
        guild, user = interaction.guild, interaction.user
        if role is None:
            await self.store.set_role(guild.id, None)
            await reply(
                interaction,
                "The birthday role is off. Any I gave out will be removed within 15 minutes.",
            )
            return

        problem = role_rules.cannot_manage(role)
        if not problem and user.id != guild.owner_id and role >= user.top_role:
            problem = "it isn't below your highest role"
        if not problem and (danger := role_rules.danger(role)):
            problem = f"{danger}, and anyone can get it by saving today as their birthday"
        if problem:
            await reply(interaction, f"I can't use {role.mention}: {problem}."[:2000])
            return

        await self.store.set_role(guild.id, role.id)
        lines = [
            f"{role.mention} will be given from midnight to midnight on each birthday. "
            "Changes apply within 15 minutes."
        ]
        if access := role_rules.extra_access(role):
            shown = ", ".join(access[:10])
            lines.append(
                f"**Careful:** it gives access to {shown}. "
                "Anyone can get in by saving today as their birthday."
            )
        await reply(interaction, "\n".join(lines))

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            needed = " and ".join(PERMISSION_NAMES[p] for p in error.missing_permissions)
            text = f"You need the {needed} permission to do that."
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
        # An exception that escapes would stop the loop until the next restart.
        try:
            await self.check_birthdays()
        except Exception:
            logger.exception("Birthday check failed; retrying in 15 minutes")
        try:
            await self.roles.check(self.clock())
        except Exception:
            logger.exception("Role check failed; retrying in 15 minutes")

    async def check_birthdays(self) -> None:
        now = self.clock()
        for count, (server, birthday) in enumerate(await self.store.announceable(), 1):
            if count % YIELD_EVERY == 0:
                await asyncio.sleep(0)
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

        async with self._busy:
            # The lookups and earlier sends take time, and either may have changed.
            if await self.store.get(guild.id, birthday.user_id) != birthday:
                return
            if await self.store.server(guild.id) != server:
                return
            picture = await self.picture_for(server, member.id)
            # Claim before sending, so two checks can never post the same birthday.
            if self._closing or not await self.store.claim(birthday, day):
                return
            try:
                await channel.send(
                    **posts.build(server, guild, member, channel, belated=late, picture=picture),
                    allowed_mentions=discord.AllowedMentions(
                        everyone=False, roles=False, users=[member]
                    ),
                )
            except Exception:
                await self.store.release(birthday, day)
                raise


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(BirthdayCog(bot, bot.store, config=bot.config))
