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

from scripts import dates

logger = logging.getLogger("discord_bot.packs")

# Words /birthday upcoming uses itself, so no pack can be called them.
RESERVED = ("users", "all")
NAME_LIMIT = 80  # A person's or character's.
PACK_NAME_LIMIT = 50
URL_LIMIT = 1000
MESSAGE_LIMIT = 200
LOCATION_LIMIT = 100
FARM_LIMIT = 100
# The line under "Today, ... is ...'s birthday!", for packs that don't set their own.
DEFAULT_MESSAGE = "{they_were} born{at_farm}{in_location} {years} ago, in {year}."
PLACEHOLDERS = ("name", "date", "they_were", "year", "years", "location", "in_location", "farm", "at_farm")
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")

# A file may have these in any order.
COLUMNS = ("id", "name", "month", "day", "image_url", "year", "pronoun", "location", "farm")
OPTIONAL_COLUMNS = ("year", "pronoun", "location", "farm")
# Each pronoun as it starts "___ born 30 years ago."
PRONOUNS = {"he": "He was", "she": "She was", "they": "They were", "it": "It was"}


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
    location: str | None = None  # Of birth, such as "Hodgenville, Kentucky".
    farm: str | None = None  # Where a racehorse was bred.


@dataclass(frozen=True)
class Pack:
    id: str  # The file's name without .csv
    name: str
    description: str
    entries: tuple[Entry, ...]
    message: str | None = None  # None is DEFAULT_MESSAGE


def _check_id(value: object, what: str) -> None:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise PackError(f"{what} {value!r} must be lowercase letters, digits and hyphens")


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
) -> Pack:
    """A pack, if everything in it can be used."""
    _check_id(pack_id, "The pack name")
    if pack_id in RESERVED:
        raise PackError(f"A pack can't be called {pack_id!r}")
    if not isinstance(name, str) or not 0 < len(name) <= PACK_NAME_LIMIT:
        raise PackError(f"The pack needs a name of up to {PACK_NAME_LIMIT} characters")
    if not entries:
        raise PackError("The pack has no birthdays")
    if message:
        if len(message) > MESSAGE_LIMIT:
            raise PackError(f"The message can be up to {MESSAGE_LIMIT} characters")
        unknown = [w for w in re.findall(r"\{(\w+)\}", message) if w.lower() not in PLACEHOLDERS]
        if unknown:
            raise PackError(f"The message has an unknown placeholder: {{{unknown[0]}}}")
    seen = set()
    for entry in entries:
        _check_id(entry.id, "The id")
        if entry.id in seen:
            raise PackError(f"The id {entry.id!r} is used twice")
        seen.add(entry.id)
        if not isinstance(entry.name, str) or not 0 < len(entry.name) <= NAME_LIMIT:
            raise PackError(f"{entry.id}: the name must be 1 to {NAME_LIMIT} characters")
        if not (
            isinstance(entry.month, int)
            and isinstance(entry.day, int)
            and dates.is_valid(entry.month, entry.day)
        ):
            raise PackError(f"{entry.id}: there is no day {entry.month}/{entry.day}")
        if entry.image_url is not None and not _is_web_address(entry.image_url):
            raise PackError(f"{entry.id}: the picture must be an https:// address")
        if entry.year is not None:
            if not (isinstance(entry.year, int) and 1 <= entry.year <= 9999):
                raise PackError(f"{entry.id}: the year must be from 1 to 9999")
            if (entry.month, entry.day) == (2, 29) and not calendar.isleap(entry.year):
                raise PackError(f"{entry.id}: there was no February 29 in {entry.year}")
        if entry.location is not None and len(entry.location) > LOCATION_LIMIT:
            raise PackError(f"{entry.id}: the location can be up to {LOCATION_LIMIT} characters")
        if entry.farm is not None and len(entry.farm) > FARM_LIMIT:
            raise PackError(f"{entry.id}: the farm can be up to {FARM_LIMIT} characters")
        if entry.pronoun is not None and entry.pronoun not in PRONOUNS:
            raise PackError(f"{entry.id}: the pronoun must be one of {', '.join(PRONOUNS)}, or empty")
    return Pack(pack_id, name, description, tuple(entries), message or None)


def read(path: Path) -> Pack:
    """
    The pack in a CSV file: "# name:", "# description:" and optionally "# message:"
    lines, then a table with the columns id, name, month, day and image_url, and
    optionally year, pronoun, location and farm.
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
            meta[key.strip().lower()] = value.strip().rstrip(",")
        reader = csv.DictReader(lines)
        names = reader.fieldnames or []
        rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as error:
        raise PackError(f"Couldn't read it as a UTF-8 CSV file ({error})") from error
    required = set(COLUMNS) - set(OPTIONAL_COLUMNS)
    if not required <= set(names) <= set(COLUMNS) or len(names) != len(set(names)):
        raise PackError(f"The column line must name these, once each: {','.join(COLUMNS)}")
    entries = []
    for row in rows:
        entry_id = (row["id"] or "").strip()
        try:
            month, day = int(row["month"]), int(row["day"])
        except (TypeError, ValueError):
            raise PackError(f"{entry_id}: month and day must be numbers") from None
        url = (row["image_url"] or "").strip() or None
        year = (row.get("year") or "").strip() or None
        if year is not None:
            try:
                year = int(year)
            except ValueError:
                raise PackError(f"{entry_id}: the year must be a number or empty") from None
        pronoun = (row.get("pronoun") or "").strip().lower() or None
        name = (row["name"] or "").strip()
        location = (row.get("location") or "").strip() or None
        farm = (row.get("farm") or "").strip() or None
        entries.append(Entry(entry_id, name, month, day, url, year, pronoun, location, farm))
    name, description = meta.get("name", ""), meta.get("description", "")
    return make(path.stem, name, description, entries, meta.get("message"))


def load_folder(folder: Path) -> dict[str, Pack]:
    """Every usable pack in the folder, by ID. A bad file is reported and skipped."""
    found = {}
    for path in sorted(folder.glob("*.csv")):
        try:
            found[path.stem] = read(path)
        except PackError as error:
            logger.warning("Skipped the birthday pack %s: %s", path.name, error)
    if found:
        logger.info("Loaded %d birthday pack(s): %s", len(found), ", ".join(found))
    return found
