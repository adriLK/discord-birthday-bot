"""The /settings command: every server setting, chosen by name."""

import logging

import discord
from discord import app_commands
from discord.ext import commands

from cogs.birthday import PERMISSION_NAMES, reply, server_zone_choices
from scripts import messages, posts, role_rules, zones
from scripts.message_modal import DefaultMessageModal, MessageModal
from scripts.store import BirthdayStore

logger = logging.getLogger("discord_bot.settings")

# The setting's value, and the option that carries its new value.
SETTINGS = {
    "channel": ("Announcement channel", "channel"),
    "timezone": ("Time zone", "timezone"),
    "message": ("Birthday messages", None),  # Typed into a pop-up.
    "default": ("Default message", None),  # Also a pop-up.
    "color": ("Card color", "color"),
    "pictures": ("Member pictures", "pictures"),
    "role": ("Birthday role", "role"),
}
CHOICES = [app_commands.Choice(name=label, value=key) for key, (label, _) in SETTINGS.items()]

# Manage Roles is needed for the role too. Otherwise someone with only Manage Server
# could use the bot to hand out roles that they can't assign themselves.
REQUIRED = {"role": ("manage_guild", "manage_roles")}
DEFAULT_REQUIRED = ("manage_guild",)

# Options that belong to a setting. "off" goes with the role.
OPTIONS = ("channel", "timezone", "color", "pictures", "role", "off")


class SettingsCog(commands.Cog):
    def __init__(self, bot: commands.Bot, store: BirthdayStore) -> None:
        self.bot = bot
        self.store = store

    @app_commands.command(
        name="settings", description="Admin: change a server setting, or see its current value."
    )
    @app_commands.guild_only()
    @app_commands.describe(
        setting="Which setting. Give no value to see what it is now.",
        channel="Announcement channel: where birthdays are posted",
        timezone="Time zone: the server's default. Type a city to search.",
        color="Card color: a hex color such as #F47FFF",
        pictures="Member pictures: let members add their own picture to their card",
        role="Birthday role: given for the birthday, then removed",
        off="Birthday role: turn it off",
    )
    @app_commands.choices(setting=CHOICES)
    @app_commands.autocomplete(timezone=server_zone_choices)
    async def settings(
        self,
        interaction: discord.Interaction,
        setting: app_commands.Choice[str],
        channel: discord.TextChannel | None = None,
        timezone: str | None = None,
        color: str | None = None,
        pictures: bool | None = None,
        role: discord.Role | None = None,
        off: bool = False,
    ) -> None:
        key = setting.value
        label, own = SETTINGS[key]

        needed = REQUIRED.get(key, DEFAULT_REQUIRED)
        missing = [p for p in needed if not getattr(interaction.permissions, p)]
        if missing:
            await reply(interaction, missing_text(missing))
            return

        given = {
            "channel": channel,
            "timezone": timezone,
            "color": color,
            "pictures": pictures,
            "role": role,
            "off": off or None,
        }
        stray = [name for name, value in given.items() if value is not None and name != own]
        if key == "role" and off:
            stray = [name for name in stray if name != "off"]
        if stray:
            await reply(
                interaction,
                f"**{label}** doesn't use " + ", ".join(f"`{name}`" for name in stray) + ". "
                "Leave those out, or choose another setting.",
            )
            return
        if key == "role" and off and role is not None:
            await reply(interaction, "Give either `role` or `off`, not both.")
            return

        if key == "channel":
            await self.channel(interaction, channel)
        elif key == "timezone":
            await self.timezone(interaction, timezone)
        elif key == "message":
            server = await self.store.server(interaction.guild_id)
            await interaction.response.send_modal(MessageModal(self.store, server))
        elif key == "default":
            server = await self.store.server(interaction.guild_id)
            await interaction.response.send_modal(DefaultMessageModal(self.store, server))
        elif key == "color":
            await self.color(interaction, color)
        elif key == "pictures":
            await self.pictures(interaction, pictures)
        else:
            await self.role(interaction, role, off)

    async def channel(
        self, interaction: discord.Interaction, channel: discord.TextChannel | None
    ) -> None:
        guild = interaction.guild
        if channel is None:
            server = await self.store.server(guild.id)
            if server.channel_id is None:
                text = "No announcement channel is set, so nothing is announced."
            else:
                text = f"Birthdays are announced in <#{server.channel_id}>."
            await reply(interaction, text)
            return
        allowed = channel.permissions_for(guild.me)
        if not (allowed.view_channel and allowed.send_messages):
            await reply(
                interaction,
                f"I can't post in {channel.mention}. "
                "Give me View Channel and Send Messages there, then run this again.",
            )
            return
        await self.store.set_channel(guild.id, channel.id)
        lines = [f"Birthdays will be announced in {channel.mention}."]
        server = await self.store.server(guild.id)
        lines += posts.problems(server, guild, channel)
        await reply(interaction, "\n".join(lines))

    async def timezone(self, interaction: discord.Interaction, timezone: str | None) -> None:
        if timezone is None:
            server = await self.store.server(interaction.guild_id)
            await reply(interaction, f"The server's time zone is **{server.timezone}**.")
            return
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
            f"The server's time zone is now **{name}**. Members who chose their own keep it.",
        )

    async def color(self, interaction: discord.Interaction, color: str | None) -> None:
        guild = interaction.guild
        if color is not None:
            value = messages.parse_color(color)
            if value is None:
                await reply(interaction, "That isn't a hex color. Use six digits, like `#F47FFF`.")
                return
            await self.store.set_embed(guild.id, value)
        server = await self.store.server(guild.id)
        shade = posts.DEFAULT_COLOR if server.embed_color is None else server.embed_color
        lines = [f"Announcements are cards with the color `#{shade:06X}`."]
        if color is not None:
            channel = guild.get_channel(server.channel_id) if server.channel_id else None
            lines += posts.problems(server, guild, channel)
        await reply(interaction, "\n".join(lines))

    async def pictures(self, interaction: discord.Interaction, pictures: bool | None) -> None:
        guild = interaction.guild
        if pictures is not None:
            await self.store.set_embed(guild.id, None, pictures)
        server = await self.store.server(guild.id)
        lines = [
            "Members can add their own picture with `/birthday picture`. "
            "Use `/birthday purge` to remove someone's."
            if server.pictures
            else "Members can't add pictures."
        ]
        if pictures is not None:
            channel = guild.get_channel(server.channel_id) if server.channel_id else None
            lines += posts.problems(server, guild, channel)
        await reply(interaction, "\n".join(lines))

    async def role(
        self, interaction: discord.Interaction, role: discord.Role | None, off: bool
    ) -> None:
        guild, user = interaction.guild, interaction.user
        if off:
            await self.store.set_role(guild.id, None)
            await reply(
                interaction,
                "The birthday role is off. Any I gave out will be removed within 15 minutes.",
            )
            return
        if role is None:
            current = (await self.store.server(guild.id)).role_id
            if current is None:
                text = "There is no birthday role. Choose one with the `role` option."
            else:
                text = f"The birthday role is <@&{current}>. Use `off` to turn it off."
            await reply(interaction, text)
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
        logger.error("/settings failed", exc_info=error)
        text = "Something went wrong. Please try again."
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await reply(interaction, text)


def missing_text(missing: list[str]) -> str:
    return "You need the " + " and ".join(PERMISSION_NAMES[p] for p in missing) + " permission to do that."


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SettingsCog(bot, bot.store))
