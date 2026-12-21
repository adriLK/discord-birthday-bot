"""Builds announcements, so that a preview and the real post can't differ."""

import io
from datetime import date

import discord

from scripts import dates, messages
from scripts.store import Server

DEFAULT_COLOR = 0xF47FFF


def build(
    server: Server,
    guild: discord.Guild,
    member: discord.Member,
    channel: discord.abc.GuildChannel | None,
    *,
    belated: bool,
    day: date,
    picture: tuple[str, bytes] | None = None,
) -> dict:
    """
    The arguments to send a post with. Day is the birthday itself, and picture is
    the member's own, if they have one.
    """
    template = messages.template(server, belated)
    text = messages.render(
        template,
        mention=member.mention,
        name=member.display_name,
        server=guild.name,
        date=dates.format_day(day.month, day.day),
    )
    # Posts are cards. Without Embed Links one wouldn't show, so post the plain text.
    if channel and not channel.permissions_for(guild.me).embed_links:
        return {"content": text}

    color = DEFAULT_COLOR if server.embed_color is None else server.embed_color
    embed = discord.Embed(description=text, color=color)
    embed.set_thumbnail(url=member.display_avatar.url)
    post = {"embed": embed}
    if picture and (channel is None or channel.permissions_for(guild.me).attach_files):
        name, data = picture
        embed.set_image(url=f"attachment://{name}")
        post["file"] = discord.File(io.BytesIO(data), filename=name)
    if messages.pings(template):
        post["content"] = member.mention  # A mention inside an embed doesn't ping.
    return post


def problems(
    server: Server, guild: discord.Guild, channel: discord.abc.GuildChannel | None
) -> list[str]:
    """Reasons a real post would fail, or look different from what was chosen."""
    if server.channel_id is None:
        return ["Announcements are off until you set a channel with `/settings`."]
    if channel is None:
        return ["The announcement channel no longer exists. Set one with `/settings`."]
    allowed = channel.permissions_for(guild.me)
    if not (allowed.view_channel and allowed.send_messages):
        return [f"I can't post in {channel.mention}."]
    if not allowed.embed_links:
        return [f"I need Embed Links in {channel.mention}. Until then I'll post plain text."]
    if server.pictures and not allowed.attach_files:
        return [
            f"I need Attach Files in {channel.mention} to post members' pictures. "
            "Until then I'll post cards without them."
        ]
    return []
