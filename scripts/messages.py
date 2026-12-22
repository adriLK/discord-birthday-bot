"""Announcement templates. Pure text handling."""

import re

from discord.utils import escape_markdown

from scripts import dates
from scripts.store import Server
from scripts.text import t

DEFAULT_MESSAGE = t("post.default")
DEFAULT_BELATED = t("post.default_late")

INPUT_LIMIT = 1000  # What the pop-up accepts.
# The default message is short, so that ten pack cards fit in one post.
DEFAULT_INPUT_LIMIT = 300
DEFAULT_RESULT_LIMIT = 500  # With the placeholders filled in.
POST_LIMIT = 2000  # Discord's limit on a message.

# The longest each placeholder can become. Escaping can double a name.
_LONGEST = {"user": 23, "name": 32 * 2, "server": 100 * 2, "date": max(len(dates.format_day(m, 30)) for m in range(1, 13))}
# Any capitalization works, so {Date} is the same as {date}.
_PLACEHOLDER = re.compile(r"\{(user|name|server|date)\}", re.IGNORECASE)
_BRACED_WORD = re.compile(r"\{(\w+)\}")


def custom(server: Server, belated: bool) -> str | None:
    """The text an admin added after the birthday message, if any."""
    return server.belated_message if belated else server.message


def default(server: Server, belated: bool) -> str:
    """The birthday message itself: the server's wording, or the built-in one."""
    own = server.default_belated if belated else server.default_message
    return own or (DEFAULT_BELATED if belated else DEFAULT_MESSAGE)


def compose(default: str, extra: str | None) -> str:
    """The birthday message, then the admin's text in a new paragraph."""
    return f"{default}\n\n{extra}" if extra else default


def template(server: Server, belated: bool) -> str:
    return compose(default(server, belated), custom(server, belated))


def normalize(text: str) -> str | None:
    """What to store. None means no added text, so clearing the box removes it."""
    return text.replace("\r\n", "\n").strip() or None


def longest_result(text: str) -> int:
    return len(_PLACEHOLDER.sub(lambda match: "x" * _LONGEST[match[1].lower()], text))


def unknown_placeholders(text: str) -> list[str]:
    return sorted(
        {f"{{{word}}}" for word in _BRACED_WORD.findall(text) if word.lower() not in _LONGEST}
    )


def plain(text: str) -> str:
    """Make a name display as typed: no formatting, links or fake mentions."""
    return escape_markdown(text).replace("<", "\\<")


def render(text: str, *, mention: str, name: str, server: str, date: str) -> str:
    values = {"user": mention, "name": plain(name), "server": plain(server), "date": date}
    # A single pass, so a member called "{server}" isn't expanded again.
    # str.format isn't used, because it would let templates read attributes.
    return _PLACEHOLDER.sub(lambda match: values[match[1].lower()], text)[:POST_LIMIT]


def pings(text: str) -> bool:
    return "{user}" in text.lower()


PICTURE_LIMIT = 2 * 1024 * 1024  # Bytes. Every member may have one, so it's modest.
PICTURE_KINDS = t("birthday.picture.kinds")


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
