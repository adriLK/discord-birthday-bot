"""The /birthday commands and the task that posts announcements."""

import asyncio
import calendar
import logging
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks

from scripts import dates, messages, posts, role_rules, storage, zones
from scripts.config import Config
from scripts.message_modal import MessageModal
from scripts.packs import Entry, Pack
from scripts.role_manager import YIELD_EVERY, RoleManager
from scripts.store import Birthday, BirthdayStore, NoBirthday, Server

logger = logging.getLogger("discord_bot.birthday")

# Every zone's offset is a multiple of 15 minutes, so this catches every midnight.
QUARTER_HOURS = [time(h, m, tzinfo=UTC) for h in range(24) for m in (0, 15, 30, 45)]

USE_SERVER_ZONE = "default"
MAX_CHOICES = 25  # Discord's limit.
UPCOMING_SHOWN = 10
SHOW_USERS, SHOW_ALL = "users", "all"  # packs.RESERVED keeps packs from using these.
UPCOMING_LOOKUPS = 100  # Caps the API calls when many members have left.
ROOM_LOOKUPS = 200  # Caps the API calls made to find pictures of people who left.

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


NO_ROOM = (
    "There isn't enough storage space for your picture right now, so it wasn't "
    "saved. Try a smaller one, or ask whoever runs the bot to make more room."
)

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
        packs: dict[str, Pack] | None = None,
    ) -> None:
        self.bot = bot
        self.store = store
        self.clock = clock
        self.config = config or Config()
        self.packs = packs or {}
        self._busy = asyncio.Lock()
        self._closing = False
        self.roles = RoleManager(bot, store, self._busy, lambda: self._closing)
        self._warned: set[tuple] = set()

    def warn_once(self, key: tuple, message: str, *args: object) -> None:
        """Log a standing problem once, not on every 15 minute check."""
        if key not in self._warned:
            self._warned.add(key)
            logger.warning(message, *args)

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

        lines = await self.save_birthday(guild_id, user_id, month.value, day, override)
        await reply(interaction, "\n".join(lines))

    async def save_birthday(
        self, guild_id: int, user_id: int, month: int, day: int, override: str | None
    ) -> list[str]:
        """Save a birthday and describe the result."""
        existing = await self.store.get(guild_id, user_id)
        now = self.clock()
        unchanged_date = existing and (existing.month, existing.day) == (month, day)
        # Saving the same date again must not cancel an announcement that is still due.
        set_at = existing.set_at if unchanged_date else now
        birthday = Birthday(guild_id, user_id, month, day, override, set_at)
        await self.store.save(birthday)

        server = await self.store.server(guild_id)
        zone = zones.resolve(override, server.timezone)
        source = "your setting" if override else "the server's default"
        lines = [f"Saved **{dates.format_day(month, day)}**, using **{zone.key}** ({source})."]
        if (month, day) == (2, 29):
            lines.append("In non-leap years it's celebrated on February 28.")
        today = now.astimezone(zone).date()
        upcoming = dates.next_occurrence(month, day, today)
        if server.channel_id is None:
            lines.append("Announcements are off until an admin sets a channel with `/settings`.")
        elif await self.store.was_announced(birthday, upcoming):
            lines.append(
                f"You were already announced for {upcoming.year}, so it won't repeat "
                f"until {upcoming.year + 1}."
            )
        elif upcoming == today:
            lines.append("That's today! I'll announce it within 15 minutes.")
        return lines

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
    @app_commands.describe(show="Members (the default), one of this server's packs, or all")
    async def upcoming(self, interaction: discord.Interaction, show: str | None = None) -> None:
        guild_id = interaction.guild_id
        choice = (show or SHOW_USERS).strip().lower()
        enabled = await self.server_packs(guild_id)
        if choice not in (SHOW_USERS, SHOW_ALL, *(pack.id for pack in enabled)):
            # The same answer whether a pack is off here or doesn't exist.
            await reply(interaction, "Pick `users`, `all` or one of this server's packs from the list.")
            return

        # Looking up members can take longer than Discord's 3-second limit.
        await interaction.response.defer(ephemeral=True, thinking=True)

        server = await self.store.server(guild_id)
        now = self.clock()
        # Sorted by days away, members before packs. The last item is the member's
        # ID, or the text of a pack birthday.
        entries: list[tuple[int, int, int | str, str, int | str]] = []
        if choice in (SHOW_USERS, SHOW_ALL):
            for birthday in await self.store.in_server(guild_id):
                try:
                    zone = zones.resolve(birthday.timezone, server.timezone)
                    today = now.astimezone(zone).date()
                    next_day = dates.next_occurrence(birthday.month, birthday.day, today)
                except Exception:
                    # One damaged row mustn't hide everybody else's birthday.
                    self.warn_once(("damaged", birthday.guild_id, birthday.user_id),
                                   "The birthday of user %d in server %d is damaged and is skipped",
                                   birthday.user_id, birthday.guild_id)
                    continue
                day = dates.format_day(birthday.month, birthday.day)
                entries.append(((next_day - today).days, 0, birthday.user_id, day, birthday.user_id))
        today = now.astimezone(zones.resolve(None, server.timezone)).date()
        for pack in enabled:
            if choice not in (SHOW_ALL, pack.id):
                continue
            for entry in pack.entries:
                next_day = dates.next_occurrence(entry.month, entry.day, today)
                label = messages.plain(entry.name)
                if choice == SHOW_ALL:
                    label += f" ({messages.plain(pack.name)})"
                day = dates.format_day(entry.month, entry.day)
                entries.append(((next_day - today).days, 1, entry.name, day, label))
        entries.sort(key=lambda item: item[:3])

        lines, lookups, gave_up = [], 0, False
        for days, kind, _, day, who in entries:
            if kind == 0:
                if lookups == UPCOMING_LOOKUPS:
                    gave_up = True
                    continue  # Pack birthdays further on need no lookup.
                lookups += 1
                try:
                    await interaction.guild.fetch_member(who)
                except discord.NotFound:
                    continue  # They left the server.
                who = f"<@{who}>"
            when = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
            lines.append(f"{who}: **{day}** ({when})")
            if len(lines) == UPCOMING_SHOWN:
                break

        if lines:
            text = "\n".join(lines)[: messages.POST_LIMIT]
        elif gave_up:
            text = f"None of the next {UPCOMING_LOOKUPS} birthdays are of current members."
        else:
            text = "No birthdays saved yet. Use `/birthday set`."
        await interaction.followup.send(text, ephemeral=True)

    async def server_packs(self, guild_id: int) -> list[Pack]:
        """The packs that are on in this server and present in the packs folder."""
        ids = await self.store.enabled_packs(guild_id)
        return [self.packs[pack_id] for pack_id in ids if pack_id in self.packs]

    @upcoming.autocomplete("show")
    async def show_choices(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        options = [("Users", SHOW_USERS), ("All", SHOW_ALL)]
        options += [(pack.name, pack.id) for pack in await self.server_packs(interaction.guild_id)]
        text = current.strip().lower()
        return [
            app_commands.Choice(name=name, value=value)
            for name, value in options
            if text in name.lower() or text in value
        ][:MAX_CHOICES]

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
                "An admin can with `/settings`.",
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
        outcome = await self.save_picture(guild_id, user_id, f"birthday.{extension}", data)
        await storage.report(self.store, self.config)
        if outcome == "gone":
            await interaction.followup.send(
                "Your birthday was removed while I was downloading, so I didn't save "
                "the picture. Save your birthday again with `/birthday set`.",
                ephemeral=True,
            )
        elif outcome == "full":
            await interaction.followup.send(NO_ROOM, ephemeral=True)
        else:
            await interaction.followup.send(
                f"Saved your {extension.upper()} picture. It will be in your birthday card.",
                ephemeral=True,
            )

    async def save_picture(
        self, guild_id: int, user_id: int, filename: str, data: bytes
    ) -> str:
        """Save someone's picture. Returns "saved", "full" or "gone" (no birthday saved)."""
        limit = self.config.picture_limit
        try:
            if await self.store.set_picture(guild_id, user_id, filename, data, limit):
                return "saved"
            # Only now that it doesn't fit are the pictures of people who left deleted.
            if await self.make_room(guild_id, user_id, len(data), limit) and (
                await self.store.set_picture(guild_id, user_id, filename, data, limit)
            ):
                return "saved"
        except NoBirthday:
            return "gone"
        logger.warning("Refused a %d byte picture: there is no room for it", len(data))
        return "full"

    async def make_room(self, guild_id: int, user_id: int, size: int, limit: int) -> bool:
        """
        Delete the pictures of people who are no longer in their server, the longest
        saved first, until a picture of this size fits. Their birthdays stay, so they
        can add a picture again if they come back. Current members' pictures are
        never touched. True if enough room was made.
        """
        others = await self.store.other_pictures(guild_id, user_id)
        excess = sum(row[2] for row in others) + size - limit
        if excess <= 0:
            return True
        for other_guild, other_user, other_size in others[:ROOM_LOOKUPS]:
            if not await self.has_left(other_guild, other_user):
                continue
            if await self.store.remove_picture(other_guild, other_user):
                logger.info(
                    "Deleted the picture of user %d, who left server %d, to make room",
                    other_user,
                    other_guild,
                )
                excess -= other_size
                if excess <= 0:
                    return True
        return False

    async def has_left(self, guild_id: int, user_id: int) -> bool:
        """True only when Discord says so: a failed lookup is not evidence of leaving."""
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            # The bot was removed from that server, so nothing there is used any more.
            return True
        if guild.unavailable:
            return False
        try:
            await guild.fetch_member(user_id)
        except discord.NotFound:
            return True
        except discord.HTTPException:
            return False
        return False

    # Copying from another server

    async def mutual_servers(self, user_id: int, here: int) -> list[discord.Guild]:
        """
        The other servers where this person saved a birthday and is still a member.
        Membership is checked with Discord, so nobody is shown a server they aren't in.
        """
        async def member_of(guild_id: int) -> discord.Guild | None:
            guild = self.bot.get_guild(guild_id)
            if guild is None or guild.unavailable:
                return None
            try:
                await guild.fetch_member(user_id)
            except discord.HTTPException:
                return None
            return guild

        ids = [g for g in await self.store.birthday_servers(user_id) if g != here]
        found = await asyncio.gather(*(member_of(g) for g in ids[:MAX_CHOICES]))
        return [guild for guild in found if guild is not None]

    @app_commands.command(
        name="copy", description="Copy your birthday and picture from another server."
    )
    @app_commands.describe(server="A server you are in where you've saved your birthday")
    async def copy(self, interaction: discord.Interaction, server: str) -> None:
        guild_id, user_id = interaction.guild_id, interaction.user.id
        # The same answer for every failure, so it never confirms which servers exist.
        refusal = (
            "I can only copy from a server you are in where you've saved a birthday. "
            "Pick one from the list."
        )
        source = int(server) if server.strip().isdecimal() and len(server.strip()) < 20 else None
        if source == guild_id:
            await reply(interaction, "That's this server. Pick another one.")
            return
        if source is None or source not in {
            guild.id for guild in await self.mutual_servers(user_id, guild_id)
        }:
            await reply(interaction, refusal)
            return
        theirs = await self.store.get(source, user_id)
        if theirs is None:
            await reply(interaction, refusal)
            return

        # Keep the time they actually celebrate in, even if this server's default differs.
        there = await self.store.server(source)
        here = await self.store.server(guild_id)
        zone = zones.resolve(theirs.timezone, there.timezone)
        override = None if zone.key == zones.resolve(None, here.timezone).key else zone.key

        lines = [f"Copied from **{self.bot.get_guild(source).name}**."]
        lines += await self.save_birthday(guild_id, user_id, theirs.month, theirs.day, override)
        picture = await self.store.get_picture(source, user_id)
        if picture is not None:
            if not here.pictures:
                lines.append(
                    "This server hasn't turned on birthday pictures, so your picture wasn't copied."
                )
            else:
                filename, data = picture
                outcome = await self.save_picture(guild_id, user_id, filename, data)
                await storage.report(self.store, self.config)
                lines.append(
                    "Copied your picture too." if outcome == "saved" else NO_ROOM
                )
        await reply(interaction, "\n".join(lines))

    @copy.autocomplete("server")
    async def source_choices(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        guilds = await self.mutual_servers(interaction.user.id, interaction.guild_id)
        text = current.strip().lower()
        return [
            app_commands.Choice(name=guild.name[:100], value=str(guild.id))
            for guild in guilds
            if text in guild.name.lower()
        ]

    async def picture_for(self, server: Server, user_id: int) -> tuple[str, bytes] | None:
        """Pictures only appear where the server allows them."""
        if not server.pictures:
            return None
        return await self.store.get_picture(server.guild_id, user_id)

    # Commands for admins. Discord can't hide individual subcommands, so these are
    # visible to everyone and the permission is checked when they run.

    @app_commands.command(name="preview", description="Admin: privately see the birthday post.")
    @app_commands.describe(belated="Show the message used when it's late")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def preview(self, interaction: discord.Interaction, belated: bool = False) -> None:
        guild = interaction.guild
        server = await self.store.server(guild.id)
        channel = guild.get_channel(server.channel_id) if server.channel_id else None
        picture = await self.picture_for(server, interaction.user.id)
        # The date shown is today, or yesterday for the late message.
        today = self.clock().astimezone(zones.resolve(None, server.timezone)).date()
        day = today - timedelta(days=1) if belated else today
        post = posts.build(
            server, guild, interaction.user, channel, belated=belated, day=day, picture=picture
        )
        await interaction.response.send_message(
            **post, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )
        notes = ["That's a preview. Nobody was pinged and nothing was recorded."]
        notes += posts.problems(server, guild, channel)
        await interaction.followup.send("\n".join(notes), ephemeral=True)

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
            await self.check_packs()
        except Exception:
            logger.exception("Birthday pack check failed; retrying in 15 minutes")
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
            self.warn_once(
                ("channel", guild.id, server.channel_id),
                "Birthday channel in server %d no longer exists",
                guild.id,
            )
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
                    **posts.build(server, guild, member, channel, belated=late, day=day, picture=picture),
                    allowed_mentions=discord.AllowedMentions(
                        everyone=False, roles=False, users=[member]
                    ),
                )
            except Exception:
                await self.store.release(birthday, day)
                raise

    # Birthday packs

    async def check_packs(self) -> None:
        for server in await self.store.pack_servers():
            try:
                await self.announce_packs(server)
            except Exception:
                logger.exception("Couldn't announce birthday packs in server %d", server.guild_id)

    async def due_in_packs(self, server: Server) -> dict[date, list[tuple[Pack, Entry]]]:
        """The server's pack birthdays still to be announced, by the day they fell on."""
        now = self.clock()
        zone = zones.resolve(None, server.timezone)
        due: dict[date, list[tuple[Pack, Entry]]] = {}
        for pack_id, enabled_at in (await self.store.enabled_packs(server.guild_id)).items():
            pack = self.packs.get(pack_id)
            if pack is None:
                self.warn_once(
                    ("pack", server.guild_id, pack_id),
                    "Server %d has the birthday pack %s on, but it isn't in the packs folder",
                    server.guild_id,
                    pack_id,
                )
                continue
            for count, entry in enumerate(pack.entries, 1):
                if count % YIELD_EVERY == 0:
                    await asyncio.sleep(0)
                day = dates.due_occurrence(entry.month, entry.day, zone, enabled_at, now)
                if day and not await self.store.was_pack_announced(
                    server.guild_id, pack_id, entry.id, day.year
                ):
                    due.setdefault(day, []).append((pack, entry))
        return due

    async def announce_packs(self, server: Server) -> None:
        guild = self.bot.get_guild(server.guild_id)
        if guild is None or guild.unavailable:
            return
        channel = guild.get_channel(server.channel_id)
        if channel is None:
            self.warn_once(
                ("channel", guild.id, server.channel_id),
                "Birthday channel in server %d no longer exists",
                guild.id,
            )
            return
        today = self.clock().astimezone(zones.resolve(None, server.timezone)).date()
        for day, birthdays in sorted((await self.due_in_packs(server)).items()):
            birthdays.sort(key=lambda pair: (pair[0].name, pair[1].name))
            size = posts.PACK_POST_SIZE
            for start in range(0, len(birthdays), size):
                batch = birthdays[start : start + size]
                await self.post_packs(server, guild, channel, day, batch, late=day < today)

    async def post_packs(
        self,
        server: Server,
        guild: discord.Guild,
        channel: discord.abc.Messageable,
        day: date,
        batch: list[tuple[Pack, Entry]],
        late: bool,
    ) -> None:
        async with self._busy:
            # Settings may have changed while earlier posts were being sent.
            if self._closing or await self.store.server(guild.id) != server:
                return
            enabled = await self.store.enabled_packs(guild.id)
            claimed = []
            for pack, entry in batch:
                if pack.id in enabled and await self.store.claim_pack_entry(
                    guild.id, pack.id, entry.id, day.year
                ):
                    claimed.append((pack, entry))
            if not claimed:
                return
            try:
                await channel.send(
                    **posts.build_pack(server, guild, channel, claimed, belated=late, day=day),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except Exception:
                for pack, entry in claimed:
                    await self.store.release_pack_entry(guild.id, pack.id, entry.id, day.year)
                raise


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(BirthdayCog(bot, bot.store, config=bot.config, packs=bot.packs))
