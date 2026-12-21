"""
Which roles are safe to hand out on birthdays.

Anyone can get the birthday role by saving today as their birthday, so it must
never carry a permission that matters.
"""

import discord

# Discord's own list of sensitive permissions, plus others usable for abuse.
RISKY = discord.Permissions.elevated() | discord.Permissions(
    mention_everyone=True,
    manage_nicknames=True,
    manage_events=True,
    mute_members=True,
    deafen_members=True,
    move_members=True,
    view_audit_log=True,
    view_guild_insights=True,
    view_creator_monetization_analytics=True,
    pin_messages=True,
    bypass_slowmode=True,
)


def _names(value: int) -> str:
    names = [name for name, on in discord.Permissions(value) if on]
    return ", ".join(name.replace("_", " ").title() for name in names)


def danger(role: discord.Role) -> str | None:
    """
    Why this role is unsafe to give to anyone who asks, if it is.

    Only permissions beyond @everyone's count, because new roles often start as
    a copy of @everyone, which can include some on the risky list.
    """
    everyone = role.guild.default_role
    gained = role.permissions.value & RISKY.value & ~everyone.permissions.value
    if gained:
        return f"it grants {_names(gained)}"
    for channel in role.guild.channels:
        allow, _ = channel.overwrites_for(role).pair()
        risky = allow.value & RISKY.value
        if risky:
            gained = risky & ~channel.permissions_for(everyone).value
            if gained:
                return f"it grants {_names(gained)} in {channel.mention}"
    return None


def cannot_manage(role: discord.Role) -> str | None:
    """Why the bot can't add or remove this role, if it can't."""
    if role.is_default():
        return "@everyone can't be a birthday role"
    if role.managed:
        return "it belongs to an integration"
    if not role.guild.me.guild_permissions.manage_roles:
        return "I need the Manage Roles permission"
    if not role.is_assignable():
        return "it's above my role. Drag my role higher in Server Settings → Roles"
    return None


def extra_access(role: discord.Role) -> list[str]:
    """Places the role opens up to see, post in or join. Allowed, but worth a warning."""
    everyone = role.guild.default_role
    if role.permissions.view_channel and not everyone.permissions.view_channel:
        return ["channels that @everyone can't see"]
    if role.permissions.send_messages and not everyone.permissions.send_messages:
        return ["channels that @everyone can't post in"]
    if role.permissions.connect and not everyone.permissions.connect:
        return ["voice channels that @everyone can't join"]
    opened = []
    for channel in role.guild.channels:
        given, normal = channel.overwrites_for(role), channel.permissions_for(everyone)
        # Text channels copy Connect from their category, where it means nothing.
        joinable = isinstance(
            channel, (discord.VoiceChannel, discord.StageChannel, discord.CategoryChannel)
        )
        if (
            (given.view_channel and not normal.view_channel)
            or (given.send_messages and not normal.send_messages)
            or (joinable and given.connect and not normal.connect)
        ):
            opened.append(channel.mention)
    return opened
