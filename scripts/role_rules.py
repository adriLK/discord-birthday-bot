"""
Which roles are safe to hand out on birthdays.

Anyone can get the birthday role by saving today as their birthday, so it must
never carry a permission that matters.
"""

import discord

from scripts.text import t

# The only permissions a birthday role may add to what @everyone has. Anything else
# is refused, including permissions Discord adds later, until it is listed here.
SAFE = discord.Permissions(
    add_reactions=True,
    attach_files=True,
    change_nickname=True,
    connect=True,
    create_events=True,
    create_expressions=True,
    create_instant_invite=True,
    create_private_threads=True,
    create_public_threads=True,
    embed_links=True,
    external_emojis=True,
    external_stickers=True,
    priority_speaker=True,
    read_message_history=True,
    read_messages=True,  # View Channel
    request_to_speak=True,
    send_messages=True,
    send_messages_in_threads=True,
    send_polls=True,
    send_tts_messages=True,
    send_voice_messages=True,
    set_voice_channel_status=True,
    speak=True,
    stream=True,
    use_application_commands=True,
    use_embedded_activities=True,
    use_external_apps=True,
    use_external_sounds=True,
    use_soundboard=True,
    use_voice_activation=True,
)


def _names(value: int) -> str:
    names = [name for name, on in discord.Permissions(value) if on]
    # Permissions newer than discord.py have no name.
    return ", ".join(name.replace("_", " ").title() for name in names) or t("role_problem.unknown_permissions")


def danger(role: discord.Role) -> str | None:
    """
    Why this role is unsafe to give to anyone who asks, if it is.

    Only permissions that aren't in SAFE and go beyond @everyone's count, because new roles often start as
    a copy of @everyone, which can include some that aren't in SAFE.
    """
    everyone = role.guild.default_role
    gained = role.permissions.value & ~SAFE.value & ~everyone.permissions.value
    if gained:
        return t("role_problem.grants", permissions=_names(gained))
    for channel in role.guild.channels:
        allow, _ = channel.overwrites_for(role).pair()
        risky = allow.value & ~SAFE.value
        if risky:
            gained = risky & ~channel.permissions_for(everyone).value
            if gained:
                names = _names(gained)
                return t("role_problem.grants_in", permissions=names, channel=channel.mention)
    return None


def cannot_manage(role: discord.Role) -> str | None:
    """Why the bot can't add or remove this role, if it can't."""
    if role.is_default():
        return t("role_problem.everyone")
    if role.managed:
        return t("role_problem.managed")
    if not role.guild.me.guild_permissions.manage_roles:
        return t("role_problem.no_manage_roles")
    if not role.is_assignable():
        return t("role_problem.above_bot")
    return None


def extra_access(role: discord.Role) -> list[str]:
    """Places the role opens up to see, post in or join. Allowed, but worth a warning."""
    everyone = role.guild.default_role
    if role.permissions.view_channel and not everyone.permissions.view_channel:
        return [t("role_access.hidden")]
    if role.permissions.send_messages and not everyone.permissions.send_messages:
        return [t("role_access.read_only")]
    if role.permissions.connect and not everyone.permissions.connect:
        return [t("role_access.voice")]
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
