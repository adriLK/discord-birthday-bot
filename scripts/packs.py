"""
Birthday packs: lists of birthdays that belong to no Discord user, one CSV file each.

The bot only reads them. Which servers have a pack on, and what has been posted, is
kept in the bot's own database, so a pack can be edited or replaced freely.
"""

import calendar
import csv
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from scripts import dates, zones
from scripts.text import t

logger = logging.getLogger("discord_bot.packs")

# Words /birthday upcoming uses itself, so no pack can be called them.
RESERVED = ("users", "all")
NAME_LIMIT = 80  # A person's or character's.
PACK_NAME_LIMIT = 50
URL_LIMIT = 1000
MESSAGE_LIMIT = 200
BIRTH_REGION_LIMIT = 100
BIRTHPLACE_LIMIT = 100
# The line under "Today, ... is ...'s birthday!", for packs that don't set their own.
DEFAULT_MESSAGE = t("pack_post.line")
PLACEHOLDERS = ("name", "date", "they_were", "year", "years", "birth_region", "in_birth_region", "birthplace", "at_birthplace")
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")

HEADERS = ("name", "description", "message", "timezone")  # The "# key: value" lines.
# A file may have these in any order.
COLUMNS = ("id", "name", "month", "day", "image_url", "year", "pronoun", "birth_region", "birthplace")
OPTIONAL_COLUMNS = ("year", "pronoun", "birth_region", "birthplace")
# Each pronoun as it starts "___ born 30 years ago."
PRONOUNS = {key: t(f"pronoun.{key}") for key in ("he", "she", "they", "it")}


class PackError(Exception):
    """A pack can't be used. The message says why."""


@dataclass(frozen=True)
class Entry:
    id: str  # Never changes, so that nobody is announced twice after an update.
    name: str
    month: int
    day: int
    image_url: str | None = None
    year: int | None = None  # Of birth. Without one, no age is given.
    pronoun: str | None = None  # A key of PRONOUNS. Without one, "they" is used.
    birth_region: str | None = None  # Of birth, such as "Hodgenville, Kentucky".
    birthplace: str | None = None  # The named place, such as a farm. birth_region is its area.


@dataclass(frozen=True)
class Pack:
    id: str  # The file's name without .csv
    name: str
    description: str
    entries: tuple[Entry, ...]
    message: str | None = None  # None is DEFAULT_MESSAGE
    timezone: str | None = None  # Its days start here. None is the server's.

    def zone(self, server_zone: str | None, use_server: bool) -> ZoneInfo:
        """Where this pack's days start, for a server with that zone and choice."""
        name = server_zone if use_server or not self.timezone else self.timezone
        return zones.resolve(None, name)


def _check_id(value: object, problem: str) -> None:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise PackError(t(problem, value=repr(value)))


def _is_web_address(url: str) -> bool:
    if len(url) > URL_LIMIT or any(c.isspace() for c in url):
        return False
    try:
        parts = urlsplit(url)
        return parts.scheme == "https" and bool(parts.hostname)
    except ValueError:
        return False


def make(
    pack_id: str,
    name: str,
    description: str,
    entries: list[Entry],
    message: str | None = None,
    timezone: str | None = None,
) -> Pack:
    """A pack, if everything in it can be used."""
    _check_id(pack_id, "terminal.pack.bad_pack_id")
    if pack_id in RESERVED:
        raise PackError(t("terminal.pack.reserved", value=repr(pack_id)))
    if not isinstance(name, str) or not 0 < len(name) <= PACK_NAME_LIMIT:
        raise PackError(t("terminal.pack.needs_name", limit=PACK_NAME_LIMIT))
    if not entries:
        raise PackError(t("terminal.pack.empty"))
    if message:
        if len(message) > MESSAGE_LIMIT:
            raise PackError(t("terminal.pack.message_too_long", limit=MESSAGE_LIMIT))
        unknown = [w for w in re.findall(r"\{(\w+)\}", message) if w.lower() not in PLACEHOLDERS]
        if unknown:
            placeholder = f"{{{unknown[0]}}}"
            raise PackError(t("terminal.pack.unknown_placeholder", placeholder=placeholder))
    if timezone:
        known = zones.canonical(timezone)
        if known is None:
            raise PackError(t("terminal.pack.unknown_zone", zone=repr(timezone)))
        timezone = known
    seen = set()
    for entry in entries:
        _check_id(entry.id, "terminal.pack.bad_entry_id")
        if entry.id in seen:
            raise PackError(t("terminal.pack.duplicate_id", value=repr(entry.id)))
        seen.add(entry.id)
        if not isinstance(entry.name, str) or not 0 < len(entry.name) <= NAME_LIMIT:
            raise PackError(t("terminal.pack.entry_name", id=entry.id, limit=NAME_LIMIT))
        if not (
            isinstance(entry.month, int)
            and isinstance(entry.day, int)
            and dates.is_valid(entry.month, entry.day)
        ):
            raise PackError(t("terminal.pack.entry_day", id=entry.id, month=entry.month, day=entry.day))
        if entry.image_url is not None and not _is_web_address(entry.image_url):
            raise PackError(t("terminal.pack.entry_picture", id=entry.id))
        if entry.year is not None:
            if not (isinstance(entry.year, int) and 1 <= entry.year <= 9999):
                raise PackError(t("terminal.pack.entry_year_range", id=entry.id))
            if (entry.month, entry.day) == (2, 29) and not calendar.isleap(entry.year):
                raise PackError(t("terminal.pack.entry_no_leap_day", id=entry.id, year=entry.year))
        if entry.birth_region is not None and len(entry.birth_region) > BIRTH_REGION_LIMIT:
            raise PackError(t("terminal.pack.entry_region", id=entry.id, limit=BIRTH_REGION_LIMIT))
        if entry.birthplace is not None and len(entry.birthplace) > BIRTHPLACE_LIMIT:
            raise PackError(t("terminal.pack.entry_birthplace", id=entry.id, limit=BIRTHPLACE_LIMIT))
        if entry.pronoun is not None and entry.pronoun not in PRONOUNS:
            raise PackError(t("terminal.pack.entry_pronoun", id=entry.id, choices=", ".join(PRONOUNS)))
    return Pack(pack_id, name, description, tuple(entries), message or None, timezone or None)


def read(path: Path) -> Pack:
    """
    The pack in a CSV file: "# name:", "# description:" and optionally "# message:" and
    "# timezone:" lines, then a table with the columns id, name, month, day and image_url, and
    optionally year, pronoun, birth_region and birthplace.
    """
    try:
        # utf-8-sig drops the mark that spreadsheet programs put at the start.
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        meta = {}
        while lines and lines[0].startswith(("#", '"#')):
            line = lines.pop(0)
            if line.startswith('"'):  # A spreadsheet quotes a line that has a comma.
                line = next(csv.reader([line]))[0]
            key, _, value = line.lstrip("#").partition(":")
            # A spreadsheet may pad a comment line with empty cells.
            key = key.strip(" ,").lower()
            if key and key not in HEADERS:
                logger.warning(t("terminal.pack.unknown_header", file=path.name, header=repr(key)))
            meta[key] = value.strip().rstrip(",")
        reader = csv.DictReader(lines)
        names = reader.fieldnames or []
        rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as error:
        raise PackError(t("terminal.pack.not_csv", error=error)) from error
    required = set(COLUMNS) - set(OPTIONAL_COLUMNS)
    if not required <= set(names) <= set(COLUMNS) or len(names) != len(set(names)):
        raise PackError(t("terminal.pack.bad_columns", columns=",".join(COLUMNS)))
    entries = []
    for row in rows:
        entry_id = (row["id"] or "").strip()
        try:
            month, day = int(row["month"]), int(row["day"])
        except (TypeError, ValueError):
            raise PackError(t("terminal.pack.not_numbers", id=entry_id)) from None
        url = (row["image_url"] or "").strip() or None
        year = (row.get("year") or "").strip() or None
        if year is not None:
            try:
                year = int(year)
            except ValueError:
                raise PackError(t("terminal.pack.year_not_number", id=entry_id)) from None
        pronoun = (row.get("pronoun") or "").strip().lower() or None
        name = (row["name"] or "").strip()
        birth_region = (row.get("birth_region") or "").strip() or None
        birthplace = (row.get("birthplace") or "").strip() or None
        entries.append(Entry(entry_id, name, month, day, url, year, pronoun, birth_region, birthplace))
    name, description = meta.get("name", ""), meta.get("description", "")
    return make(path.stem, name, description, entries, meta.get("message"), meta.get("timezone"))


def load_folder(folder: Path) -> dict[str, Pack]:
    """Every usable pack in the folder, by ID. A bad file is reported and skipped."""
    found = {}
    for path in sorted(folder.glob("*.csv")):
        try:
            found[path.stem] = read(path)
        except PackError as error:
            logger.warning(t("terminal.pack.skipped", file=path.name, reason=error))
    if found:
        logger.info(t("terminal.pack.loaded", count=len(found), names=", ".join(found)))
    return found
