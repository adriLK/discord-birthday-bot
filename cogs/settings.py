"""The /settings command: every server setting, chosen by name."""

import logging

import discord
from discord import app_commands
from discord.ext import commands

from cogs.birthday import PERMISSION_NAMES, reply, server_zone_choices
from scripts import messages, posts, role_rules, zones
from scripts.message_modal import DefaultMessageModal, MessageModal
from scripts.store import BirthdayStore
from scripts.text import t

logger = logging.getLogger("discord_bot.settings")

# The setting's value, and the option that carries its new value.
SETTINGS = {
    "channel": (t("settings.command.choice_channel"), "channel"),
    "timezone": (t("settings.command.choice_timezone"), "timezone"),
    "message": (t("settings.command.choice_message"), None),  # Typed into a pop-up.
    "default": (t("settings.command.choice_default"), None),  # Also a pop-up.
    "color": (t("settings.command.choice_color"), "color"),
    "pictures": (t("settings.command.choice_pictures"), "pictures"),
    "role": (t("settings.command.choice_role"), "role"),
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
        name="settings", description=t("settings.command.description")
    )
    @app_commands.guild_only()
    @app_commands.describe(
        setting=t("settings.command.setting"),
        channel=t("settings.command.channel"),
        timezone=t("settings.command.timezone"),
        color=t("settings.command.color"),
        pictures=t("settings.command.pictures"),
        role=t("settings.command.role"),
        off=t("settings.command.off"),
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
                t(
                    "settings.stray",
                    setting=label,
                    options=", ".join(f"`{name}`" for name in stray),
                ),
            )
            return
        if key == "role" and off and role is not None:
            await reply(interaction, t("settings.role_and_off"))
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
                text = t("settings.channel.unset")
            else:
                text = t("settings.channel.current", channel=f"<#{server.channel_id}>")
            await reply(interaction, text)
            return
        allowed = channel.permissions_for(guild.me)
        if not (allowed.view_channel and allowed.send_messages):
            await reply(interaction, t("settings.channel.cannot_post", channel=channel.mention))
            return
        await self.store.set_channel(guild.id, channel.id)
        lines = [t("settings.channel.saved", channel=channel.mention)]
        server = await self.store.server(guild.id)
        lines += posts.problems(server, guild, channel)
        await reply(interaction, "\n".join(lines))

    async def timezone(self, interaction: discord.Interaction, timezone: str | None) -> None:
        if timezone is None:
            server = await self.store.server(interaction.guild_id)
            await reply(interaction, t("settings.timezone.current", zone=server.timezone))
            return
        name = zones.canonical(timezone)
        if name is None:
            await reply(interaction, t("settings.timezone.unknown"))
            return
        await self.store.set_timezone(interaction.guild_id, name)
        await reply(interaction, t("settings.timezone.saved", zone=name))

    async def color(self, interaction: discord.Interaction, color: str | None) -> None:
        guild = interaction.guild
        if color is not None:
            value = messages.parse_color(color)
            if value is None:
                await reply(interaction, t("settings.color.bad"))
                return
            await self.store.set_embed(guild.id, value)
        server = await self.store.server(guild.id)
        shade = posts.DEFAULT_COLOR if server.embed_color is None else server.embed_color
        lines = [t("settings.color.current", color=f"{shade:06X}")]
        if color is not None:
            channel = guild.get_channel(server.channel_id) if server.channel_id else None
            lines += posts.problems(server, guild, channel)
        await reply(interaction, "\n".join(lines))

    async def pictures(self, interaction: discord.Interaction, pictures: bool | None) -> None:
        guild = interaction.guild
        if pictures is not None:
            await self.store.set_embed(guild.id, None, pictures)
        server = await self.store.server(guild.id)
        lines = [t("settings.pictures.on" if server.pictures else "settings.pictures.off")]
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
            await reply(interaction, t("settings.role.turned_off"))
            return
        if role is None:
            current = (await self.store.server(guild.id)).role_id
            if current is None:
                text = t("settings.role.unset")
            else:
                text = t("settings.role.current", role=f"<@&{current}>")
            await reply(interaction, text)
            return

        problem = role_rules.cannot_manage(role)
        if not problem and user.id != guild.owner_id and role >= user.top_role:
            problem = t("settings.role.not_below_yours")
        if not problem and (danger := role_rules.danger(role)):
            problem = t("settings.role.dangerous", reason=danger)
        if problem:
            await reply(interaction, t("settings.role.cannot_use", role=role.mention, problem=problem)[:2000])
            return

        await self.store.set_role(guild.id, role.id)
        lines = [t("settings.role.saved", role=role.mention)]
        if access := role_rules.extra_access(role):
            shown = ", ".join(access[:10])
            lines.append(t("settings.role.extra_access", places=shown))
        await reply(interaction, "\n".join(lines))

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        logger.error(t("terminal.announce.settings_failed"), exc_info=error)
        text = t("common.error")
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await reply(interaction, text)


def missing_text(missing: list[str]) -> str:
    needed = t("common.and").join(PERMISSION_NAMES[p] for p in missing)
    return t("common.missing_permission", permissions=needed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SettingsCog(bot, bot.store))
