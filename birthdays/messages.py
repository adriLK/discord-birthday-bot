"""Announcement templates. Pure text handling."""

import re

from discord.utils import escape_markdown

from birthdays.store import Server

DEFAULT_MESSAGE = "🎂 Happy birthday, {user}!"
DEFAULT_BELATED = "🎂 Happy belated birthday, {user}!"

INPUT_LIMIT = 1000  # What the pop-up accepts.
POST_LIMIT = 2000  # Discord's limit on a message.

# The longest each placeholder can become. Escaping can double a name.
_LONGEST = {"user": 23, "name": 32 * 2, "server": 100 * 2}
_PLACEHOLDER = re.compile(r"\{(user|name|server)\}")
_BRACED_WORD = re.compile(r"\{(\w+)\}")


def template(server: Server, belated: bool) -> str:
    if belated:
        return server.belated_message or DEFAULT_BELATED
    return server.message or DEFAULT_MESSAGE


def normalize(text: str, default: str) -> str | None:
    """What to store. None means the default, so clearing the box resets it."""
    text = text.replace("\r\n", "\n").strip()
    return None if text in ("", default) else text


def longest_result(text: str) -> int:
    return len(_PLACEHOLDER.sub(lambda match: "x" * _LONGEST[match[1]], text))


def unknown_placeholders(text: str) -> list[str]:
    return sorted(
        {f"{{{word}}}" for word in _BRACED_WORD.findall(text) if word not in _LONGEST}
    )


def plain(text: str) -> str:
    """Make a name display as typed: no formatting, links or fake mentions."""
    return escape_markdown(text).replace("<", "\\<")


def render(text: str, *, mention: str, name: str, server: str) -> str:
    values = {"user": mention, "name": plain(name), "server": plain(server)}
    # A single pass, so a member called "{server}" isn't expanded again.
    # str.format isn't used, because it would let templates read attributes.
    return _PLACEHOLDER.sub(lambda match: values[match[1]], text)[:POST_LIMIT]


def pings(text: str) -> bool:
    return "{user}" in text


PICTURE_LIMIT = 2 * 1024 * 1024  # Bytes. Every member may have one, so it's modest.
PICTURE_KINDS = "PNG, JPEG, GIF or WebP"


def sniff_image(data: bytes) -> str | None:
    """The file extension if the bytes are a picture Discord can show, judged by
    what's inside, not by the name or type that came with it."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def parse_color(text: str) -> int | None:
    match = re.fullmatch(r"#?([0-9a-fA-F]{6})", text.strip())
    return int(match[1], 16) if match else None
