"""Builds announcements, so that a preview and the real post can't differ."""

import io
import re
from datetime import date

import discord

from scripts import dates, messages
from scripts.packs import (
    DEFAULT_MESSAGE,
    PACK_NAME_LIMIT,
    PLACEHOLDERS,
    PRONOUNS,
    Entry,
    Pack,
)
from scripts.store import Server
from scripts.text import t

DEFAULT_COLOR = 0xF47FFF
PACK_POST_SIZE = 10  # Discord's limit on cards in one message.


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


def pack_message(pack: Pack, entry: Entry, day: date) -> str | None:
    """
    The line under a pack birthday: the pack's own message, or the default. None if
    it mentions the year, town or birthplace and the entry has none.
    """
    template = pack.message or DEFAULT_MESSAGE
    values = {"name": messages.plain(entry.name), "date": dates.format_day(day.month, day.day)}
    values["they_were"] = PRONOUNS.get(entry.pronoun, PRONOUNS["they"])
    # {in_birth_region} is for sentences that read fine without a place.
    values["in_birth_region"] = ""
    if entry.birth_region:
        values["birth_region"] = messages.plain(entry.birth_region)
        values["in_birth_region"] = t(
            "pack_post.in_birth_region", birth_region=values["birth_region"]
        )
    values["at_birthplace"] = ""
    if entry.birthplace:
        values["birthplace"] = messages.plain(entry.birthplace)
        values["at_birthplace"] = t("pack_post.at_birthplace", birthplace=values["birthplace"])
    if entry.year is not None and day.year > entry.year:
        years = day.year - entry.year
        values["year"] = str(entry.year)
        key = "pack_post.one_year" if years == 1 else "pack_post.many_years"
        values["years"] = t(key, count=years)
    pattern = re.compile(r"\{(%s)\}" % "|".join(PLACEHOLDERS), re.IGNORECASE)
    if any(word.lower() not in values for word in pattern.findall(template)):
        return None
    return pattern.sub(lambda match: values[match[1].lower()], template)


def build_pack(
    server: Server,
    guild: discord.Guild,
    channel: discord.abc.GuildChannel | None,
    birthdays: list[tuple[Pack, Entry]],
    *,
    belated: bool,
    day: date,
) -> dict:
    """
    One post for up to PACK_POST_SIZE pack birthdays that fall on the same day. Each
    has a card like a member's: the same wording, then the age, then the picture at
    full width. The server's default message is used, but not its added text, which
    is written for members. Nobody is pinged, so {user} becomes the name.
    """
    template = messages.default(server, belated)
    date_text = dates.format_day(day.month, day.day)
    texts = []
    for pack, entry in birthdays:
        text = messages.render(
            template,
            mention=messages.plain(entry.name),
            name=entry.name,
            server=guild.name,
            date=date_text,
        )[: messages.DEFAULT_RESULT_LIMIT]
        more = pack_message(pack, entry, day)
        texts.append(f"{text}\n{more}" if more else text)
    if channel and not channel.permissions_for(guild.me).embed_links:
        return {"content": "\n\n".join(texts)[: messages.POST_LIMIT]}

    color = DEFAULT_COLOR if server.embed_color is None else server.embed_color
    # Discord allows 6000 characters across a message's cards, footers included.
    room = 6000 // len(birthdays) - PACK_NAME_LIMIT - 10
    embeds = []
    for (pack, entry), text in zip(birthdays, texts):
        embed = discord.Embed(description=text[:room], color=color)
        embed.set_footer(text=pack.name)
        if entry.image_url:
            embed.set_image(url=entry.image_url)  # Discord fetches it, not the bot.
        embeds.append(embed)
    return {"embeds": embeds}


def problems(
    server: Server, guild: discord.Guild, channel: discord.abc.GuildChannel | None
) -> list[str]:
    """Reasons a real post would fail, or look different from what was chosen."""
    if server.channel_id is None:
        return [t("problem.no_channel")]
    if channel is None:
        return [t("problem.channel_gone")]
    allowed = channel.permissions_for(guild.me)
    if not (allowed.view_channel and allowed.send_messages):
        return [t("problem.cannot_post", channel=channel.mention)]
    if not allowed.embed_links:
        return [t("problem.no_embeds", channel=channel.mention)]
    if server.pictures and not allowed.attach_files:
        return [t("problem.no_files", channel=channel.mention)]
    return []
