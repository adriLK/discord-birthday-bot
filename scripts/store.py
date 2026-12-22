"""SQLite storage."""

import asyncio
import logging
import tempfile
from dataclasses import astuple, dataclass, fields
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Self

import aiosqlite

from scripts import migrations, picture_files
from scripts.text import t

logger = logging.getLogger("discord_bot.store")

# The original tables. Every later change is in migrations.py.
SCHEMA = """
CREATE TABLE IF NOT EXISTS servers (
    guild_id   INTEGER PRIMARY KEY,
    channel_id INTEGER,
    timezone   TEXT NOT NULL DEFAULT 'UTC'
);
CREATE TABLE IF NOT EXISTS birthdays (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    month    INTEGER NOT NULL,
    day      INTEGER NOT NULL,
    timezone TEXT,              -- NULL follows the server
    set_at   INTEGER NOT NULL,  -- Unix time, so past birthdays aren't announced
    PRIMARY KEY (guild_id, user_id)
);
-- Separate from scripts so that removing and re-adding can't repeat a post.
CREATE TABLE IF NOT EXISTS announcements (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    year     INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id, year)
);
"""


@dataclass(frozen=True)
class Server:
    guild_id: int
    channel_id: int | None = None
    timezone: str = "UTC"
    message: str | None = None
    belated_message: str | None = None
    embed_color: int | None = None
    role_id: int | None = None
    pictures: bool = False  # Whether members may have a picture in their card
    default_message: str | None = None  # None is the built-in wording
    default_belated: str | None = None


@dataclass(frozen=True)
class Birthday:
    guild_id: int
    user_id: int
    month: int
    day: int
    timezone: str | None
    set_at: datetime


# Each field is the column of the same name, so queries and rows are built from the
# fields, and a new one can't shift the others out of place.
SERVER_FIELDS = tuple(field.name for field in fields(Server))
BIRTHDAY_FIELDS = tuple(field.name for field in fields(Birthday))
SERVER_COLUMNS = ", ".join(f"s.{name}" for name in SERVER_FIELDS)
BIRTHDAY_COLUMNS = ", ".join(f"b.{name}" for name in BIRTHDAY_FIELDS)


class NoBirthday(Exception):
    """A picture was offered for someone whose birthday isn't saved (any more)."""


@dataclass(frozen=True)
class RoleGrant:
    guild_id: int
    user_id: int
    role_id: int


def _server(row: tuple) -> Server:
    values = dict(zip(SERVER_FIELDS, row, strict=True))
    values["pictures"] = bool(values["pictures"])
    return Server(**values)


def _birthday(row: tuple) -> Birthday:
    values = dict(zip(BIRTHDAY_FIELDS, row, strict=True))
    values["set_at"] = datetime.fromtimestamp(values["set_at"], UTC)
    return Birthday(**values)


class BirthdayStore:
    def __init__(
        self,
        connection: aiosqlite.Connection,
        pictures: Path,
        scratch: tempfile.TemporaryDirectory | None = None,
    ) -> None:
        self._db = connection
        self._pictures = pictures
        self._scratch = scratch
        # Saving and removing pictures touches a file and a row, which must agree.
        self._picture_lock = asyncio.Lock()

    @classmethod
    async def open(cls, path: Path | str, pictures: Path | None = None) -> Self:
        """
        Pictures are kept as files in a folder named pictures beside the database,
        unless told otherwise. A database in memory gets a folder that is deleted
        when the store is closed.
        """
        scratch = None
        if pictures is None:
            if str(path) == ":memory:":
                scratch = tempfile.TemporaryDirectory(prefix="birthday-pictures-")
                pictures = Path(scratch.name)
            else:
                pictures = Path(path).parent / "pictures"
        # Autocommit: every statement below is a complete transaction by itself.
        connection = await aiosqlite.connect(path, isolation_level=None)
        try:
            await migrations.prepare(connection, path)
            await connection.executescript(SCHEMA)
            await migrations.upgrade(connection, pictures)
        except BaseException:
            await connection.close()  # An open connection keeps the process alive.
            if scratch:
                scratch.cleanup()
            raise
        store = cls(connection, pictures, scratch)
        await store.sweep_pictures()
        return store

    async def close(self) -> None:
        await self._db.close()
        if self._scratch:
            self._scratch.cleanup()

    async def server(self, guild_id: int) -> Server:
        async with self._db.execute(
            f"SELECT {SERVER_COLUMNS} FROM servers s WHERE s.guild_id = ?",
            (guild_id,),
        ) as cursor:
            row = await cursor.fetchone()
        return _server(row) if row else Server(guild_id)

    async def set_channel(self, guild_id: int, channel_id: int) -> None:
        await self._db.execute(
            "INSERT INTO servers (guild_id, channel_id) VALUES (?, ?) "
            "ON CONFLICT (guild_id) DO UPDATE SET channel_id = excluded.channel_id",
            (guild_id, channel_id),
        )

    async def set_timezone(self, guild_id: int, timezone: str) -> None:
        await self._db.execute(
            "INSERT INTO servers (guild_id, timezone) VALUES (?, ?) "
            "ON CONFLICT (guild_id) DO UPDATE SET timezone = excluded.timezone",
            (guild_id, timezone),
        )

    async def set_messages(
        self, guild_id: int, message: str | None, belated_message: str | None
    ) -> None:
        await self._db.execute(
            "INSERT INTO servers (guild_id, message, belated_message) VALUES (?, ?, ?) "
            "ON CONFLICT (guild_id) DO UPDATE SET "
            "message = excluded.message, belated_message = excluded.belated_message",
            (guild_id, message, belated_message),
        )

    async def set_default_messages(
        self, guild_id: int, message: str | None, belated_message: str | None
    ) -> None:
        """The server's own wording for the birthday message. None is the built-in one."""
        await self._db.execute(
            "INSERT INTO servers (guild_id, default_message, default_belated) VALUES (?, ?, ?) "
            "ON CONFLICT (guild_id) DO UPDATE SET "
            "default_message = excluded.default_message, "
            "default_belated = excluded.default_belated",
            (guild_id, message, belated_message),
        )

    async def set_embed(
        self, guild_id: int, color: int | None, pictures: bool | None = None
    ) -> None:
        """The card's color, and whether members may add pictures. None keeps a setting."""
        flag = None if pictures is None else int(pictures)
        await self._db.execute(
            "INSERT INTO servers (guild_id, embed_color, pictures) "
            "VALUES (?, ?, COALESCE(?, 0)) "
            "ON CONFLICT (guild_id) DO UPDATE SET "
            "embed_color = COALESCE(excluded.embed_color, embed_color), "
            "pictures = CASE WHEN ? IS NULL THEN pictures ELSE ? END",
            (guild_id, color, flag, flag, flag),
        )

    async def set_role(self, guild_id: int, role_id: int | None) -> None:
        await self._db.execute(
            "INSERT INTO servers (guild_id, role_id) VALUES (?, ?) "
            "ON CONFLICT (guild_id) DO UPDATE SET role_id = excluded.role_id",
            (guild_id, role_id),
        )

    async def save(self, birthday: Birthday) -> None:
        values = dict(zip(BIRTHDAY_FIELDS, astuple(birthday), strict=True))
        values["set_at"] = int(birthday.set_at.timestamp())
        await self._db.execute(
            f"INSERT OR REPLACE INTO birthdays ({', '.join(BIRTHDAY_FIELDS)}) "
            f"VALUES ({', '.join('?' * len(BIRTHDAY_FIELDS))})",
            tuple(values[name] for name in BIRTHDAY_FIELDS),
        )

    async def get(self, guild_id: int, user_id: int) -> Birthday | None:
        async with self._db.execute(
            f"SELECT {BIRTHDAY_COLUMNS} FROM birthdays b "
            "WHERE b.guild_id = ? AND b.user_id = ?",
            (guild_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        return _birthday(row) if row else None

    async def remove(self, guild_id: int, user_id: int) -> bool:
        async with self._db.execute(
            "DELETE FROM birthdays WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ) as cursor:
            removed = cursor.rowcount > 0
        await self.remove_picture(guild_id, user_id)
        # The role's history keeps the year, but mustn't keep the date.
        await self._db.execute(
            "UPDATE birthday_days SET month = NULL, day = NULL, ends_at = 0 "
            "WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        return removed

    async def purge(self, guild_id: int, user_id: int) -> bool:
        """
        Erase everything held about someone in a server, including the years they
        were announced or given the role. True if there was anything to erase.

        held_roles is kept: it is the bot's duty to take back a role it gave, and
        with the birthday gone the next check does that.
        """
        found = False
        for table in ("birthdays", "announcements", "birthday_days"):
            async with self._db.execute(
                f"DELETE FROM {table} WHERE guild_id = ? AND user_id = ?",
                (guild_id, user_id),
            ) as cursor:
                found = found or cursor.rowcount > 0
        return await self.remove_picture(guild_id, user_id) or found

    async def set_picture(
        self,
        guild_id: int,
        user_id: int,
        filename: str,
        data: bytes,
        limit: int | None = None,
    ) -> bool:
        """
        Save a picture, replacing the person's old one. With a limit, in bytes, it is
        saved only if all pictures would still fit, and False means they wouldn't.
        The check and the save are one statement, so two uploads at once can't both
        squeeze in. The filename's extension says what kind of picture it is.

        A picture belongs to a birthday. If the birthday is gone, perhaps removed while
        the picture was downloading, nothing is saved and NoBirthday is raised.
        """
        final = picture_files.path_for(self._pictures, guild_id, user_id, filename)
        async with self._picture_lock:
            old = await self._picture_name(guild_id, user_id)
            # The file goes down first, under a temporary name, so that a row is never
            # saved for a picture that couldn't be written.
            temp = await asyncio.to_thread(picture_files.write_unfinished, final, data)
            saved = False
            try:
                async with self._db.execute(
                    "INSERT OR REPLACE INTO birthday_pictures "
                    "(guild_id, user_id, filename, size) "
                    "SELECT ?1, ?2, ?3, ?4 WHERE "
                    "EXISTS (SELECT 1 FROM birthdays WHERE guild_id = ?1 AND user_id = ?2) "
                    "AND (?5 IS NULL OR ?5 >= ?4 + ("
                    "  SELECT COALESCE(SUM(size), 0) FROM birthday_pictures"
                    "  WHERE NOT (guild_id = ?1 AND user_id = ?2)))",
                    (guild_id, user_id, filename, len(data), limit),
                ) as cursor:
                    saved = cursor.rowcount > 0
                if saved:
                    await asyncio.to_thread(picture_files.finish, temp, final)
            except BaseException:
                await asyncio.to_thread(picture_files.discard, temp)
                if saved:  # The file couldn't be put in place, so don't claim it was.
                    await self._db.execute(
                        "DELETE FROM birthday_pictures WHERE guild_id = ? AND user_id = ?",
                        (guild_id, user_id),
                    )
                raise
            if not saved:
                await asyncio.to_thread(picture_files.discard, temp)
                if await self.get(guild_id, user_id) is None:
                    raise NoBirthday
                return False
            if old and old != filename:
                # A different kind of picture is a different file name.
                other = picture_files.path_for(self._pictures, guild_id, user_id, old)
                await asyncio.to_thread(picture_files.discard, other)
            return True

    async def _picture_name(self, guild_id: int, user_id: int) -> str | None:
        async with self._db.execute(
            "SELECT filename FROM birthday_pictures WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        return row[0] if row else None

    async def get_picture(self, guild_id: int, user_id: int) -> tuple[str, bytes] | None:
        """A person's picture as its file name and bytes. None if there's no file."""
        filename = await self._picture_name(guild_id, user_id)
        if filename is None:
            return None
        path = picture_files.path_for(self._pictures, guild_id, user_id, filename)
        data = await asyncio.to_thread(picture_files.read, path)
        if data is None:
            logger.warning(t("terminal.storage.file_missing", user=user_id, server=guild_id))
            return None
        return filename, data

    async def other_pictures(self, guild_id: int, user_id: int) -> list[tuple[int, int, int]]:
        """
        Everyone else's pictures as (server, user, bytes), the longest saved first.
        Saving a picture again counts as saving it anew.
        """
        async with self._db.execute(
            "SELECT guild_id, user_id, size FROM birthday_pictures "
            "WHERE NOT (guild_id = ? AND user_id = ?) ORDER BY rowid",
            (guild_id, user_id),
        ) as cursor:
            return list(await cursor.fetchall())

    async def birthday_servers(self, user_id: int) -> list[int]:
        """The servers where this person has saved a birthday."""
        async with self._db.execute(
            "SELECT guild_id FROM birthdays WHERE user_id = ? ORDER BY guild_id", (user_id,)
        ) as cursor:
            return [row[0] for row in await cursor.fetchall()]

    async def picture_totals(self) -> tuple[int, int]:
        """How many pictures are saved, and the bytes they take."""
        async with self._db.execute(
            "SELECT COUNT(*), COALESCE(SUM(size), 0) FROM birthday_pictures"
        ) as cursor:
            count, size = await cursor.fetchone()
        return count, size

    async def remove_picture(self, guild_id: int, user_id: int) -> bool:
        async with self._picture_lock:
            filename = await self._picture_name(guild_id, user_id)
            if filename is None:
                return False
            await self._db.execute(
                "DELETE FROM birthday_pictures WHERE guild_id = ? AND user_id = ?",
                (guild_id, user_id),
            )
            path = picture_files.path_for(self._pictures, guild_id, user_id, filename)
            await asyncio.to_thread(picture_files.discard, path)
            return True

    async def sweep_pictures(self) -> None:
        """Tidy up after a crash or hand-deleted files, and say what was found."""
        async with self._db.execute(
            "SELECT guild_id, user_id, filename FROM birthday_pictures"
        ) as cursor:
            keep = {
                picture_files.path_for(self._pictures, *row) for row in await cursor.fetchall()
            }
        removed, missing = await asyncio.to_thread(picture_files.sweep, self._pictures, keep)
        if removed:
            logger.info(t("terminal.storage.swept", count=removed))
        if missing:
            logger.warning(t("terminal.storage.missing_files", count=missing, folder=self._pictures))

    async def in_server(self, guild_id: int) -> list[Birthday]:
        async with self._db.execute(
            f"SELECT {BIRTHDAY_COLUMNS} FROM birthdays b WHERE b.guild_id = ?",
            (guild_id,),
        ) as cursor:
            return [_birthday(row) for row in await cursor.fetchall()]

    async def announceable(self) -> list[tuple[Server, Birthday]]:
        """Every birthday in a server that has chosen an announcement channel."""
        return await self._with_servers("s.channel_id IS NOT NULL")

    async def with_role(self) -> list[tuple[Server, Birthday]]:
        """Every birthday in a server that has chosen a birthday role."""
        return await self._with_servers("s.role_id IS NOT NULL")

    async def _with_servers(self, condition: str) -> list[tuple[Server, Birthday]]:
        async with self._db.execute(
            f"SELECT {SERVER_COLUMNS}, {BIRTHDAY_COLUMNS} "
            f"FROM birthdays b JOIN servers s USING (guild_id) WHERE {condition}"
        ) as cursor:
            rows = await cursor.fetchall()
        split = len(SERVER_FIELDS)
        return [(_server(row[:split]), _birthday(row[split:])) for row in rows]

    async def was_announced(self, birthday: Birthday, day: date) -> bool:
        async with self._db.execute(
            "SELECT 1 FROM announcements WHERE guild_id = ? AND user_id = ? AND year = ?",
            (birthday.guild_id, birthday.user_id, day.year),
        ) as cursor:
            return await cursor.fetchone() is not None

    async def claim(self, birthday: Birthday, day: date) -> bool:
        """Record an announcement. False means it was already recorded."""
        async with self._db.execute(
            "INSERT OR IGNORE INTO announcements (guild_id, user_id, year) VALUES (?, ?, ?)",
            (birthday.guild_id, birthday.user_id, day.year),
        ) as cursor:
            return cursor.rowcount > 0

    async def release(self, birthday: Birthday, day: date) -> None:
        """Undo a claim whose message couldn't be sent, so that it is retried."""
        await self._db.execute(
            "DELETE FROM announcements WHERE guild_id = ? AND user_id = ? AND year = ?",
            (birthday.guild_id, birthday.user_id, day.year),
        )

    # Birthday packs

    async def enable_pack(self, guild_id: int, pack_id: str, now: datetime) -> bool:
        """False if it was on already, which keeps the time it was first turned on."""
        async with self._db.execute(
            "INSERT OR IGNORE INTO server_packs (guild_id, pack_id, enabled_at) VALUES (?, ?, ?)",
            (guild_id, pack_id, int(now.timestamp())),
        ) as cursor:
            return cursor.rowcount > 0

    async def disable_pack(self, guild_id: int, pack_id: str) -> bool:
        async with self._db.execute(
            "DELETE FROM server_packs WHERE guild_id = ? AND pack_id = ?", (guild_id, pack_id)
        ) as cursor:
            return cursor.rowcount > 0

    async def enabled_packs(self, guild_id: int) -> dict[str, datetime]:
        """The IDs of the server's packs, and when each was turned on."""
        async with self._db.execute(
            "SELECT pack_id, enabled_at FROM server_packs WHERE guild_id = ? ORDER BY pack_id",
            (guild_id,),
        ) as cursor:
            return {
                pack_id: datetime.fromtimestamp(at, UTC)
                for pack_id, at in await cursor.fetchall()
            }

    async def server_zone_packs(self, guild_id: int) -> set[str]:
        """The server's packs that follow its time zone rather than their own."""
        async with self._db.execute(
            "SELECT pack_id FROM server_packs WHERE guild_id = ? AND server_zone", (guild_id,)
        ) as cursor:
            return {pack_id for (pack_id,) in await cursor.fetchall()}

    async def set_pack_zone(self, guild_id: int, pack_id: str, server_zone: bool) -> bool:
        """False if the pack isn't on here."""
        async with self._db.execute(
            "UPDATE server_packs SET server_zone = ? WHERE guild_id = ? AND pack_id = ?",
            (int(server_zone), guild_id, pack_id),
        ) as cursor:
            return cursor.rowcount > 0

    async def pack_servers(self) -> list[Server]:
        """Servers with an announcement channel and at least one pack."""
        async with self._db.execute(
            f"SELECT {SERVER_COLUMNS} FROM servers s WHERE s.channel_id IS NOT NULL "
            "AND EXISTS (SELECT 1 FROM server_packs p WHERE p.guild_id = s.guild_id)"
        ) as cursor:
            return [_server(row) for row in await cursor.fetchall()]

    async def was_pack_announced(
        self, guild_id: int, pack_id: str, entry_id: str, year: int
    ) -> bool:
        async with self._db.execute(
            "SELECT 1 FROM pack_announcements "
            "WHERE guild_id = ? AND pack_id = ? AND entry_id = ? AND year = ?",
            (guild_id, pack_id, entry_id, year),
        ) as cursor:
            return await cursor.fetchone() is not None

    async def claim_pack_entry(
        self, guild_id: int, pack_id: str, entry_id: str, year: int
    ) -> bool:
        """Record an announcement. False means it was already recorded."""
        async with self._db.execute(
            "INSERT OR IGNORE INTO pack_announcements (guild_id, pack_id, entry_id, year) "
            "VALUES (?, ?, ?, ?)",
            (guild_id, pack_id, entry_id, year),
        ) as cursor:
            return cursor.rowcount > 0

    async def release_pack_entry(
        self, guild_id: int, pack_id: str, entry_id: str, year: int
    ) -> None:
        """Undo a claim whose message couldn't be sent, so that it is retried."""
        await self._db.execute(
            "DELETE FROM pack_announcements "
            "WHERE guild_id = ? AND pack_id = ? AND entry_id = ? AND year = ?",
            (guild_id, pack_id, entry_id, year),
        )

    # The birthday role

    async def start_day(self, birthday: Birthday, day: date, ends_at: datetime) -> None:
        """Begin someone's role day. This does nothing if they already had one that year."""
        await self._db.execute(
            "INSERT OR IGNORE INTO birthday_days "
            "(guild_id, user_id, year, month, day, ends_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                birthday.guild_id,
                birthday.user_id,
                day.year,
                birthday.month,
                birthday.day,
                int(ends_at.timestamp()),
            ),
        )

    async def wanted_roles(self, now: datetime) -> set[RoleGrant]:
        """Who should have which role now: a running day, and an unchanged birthday."""
        async with self._db.execute(
            "SELECT d.guild_id, d.user_id, s.role_id FROM birthday_days d "
            "JOIN servers s USING (guild_id) "
            "JOIN birthdays b USING (guild_id, user_id, month, day) "
            "WHERE d.ends_at > ? AND s.role_id IS NOT NULL",
            (now.timestamp(),),
        ) as cursor:
            return {RoleGrant(*row) for row in await cursor.fetchall()}

    async def is_wanted(self, grant: RoleGrant, now: datetime) -> bool:
        async with self._db.execute(
            "SELECT 1 FROM birthday_days d "
            "JOIN servers s USING (guild_id) "
            "JOIN birthdays b USING (guild_id, user_id, month, day) "
            "WHERE d.guild_id = ? AND d.user_id = ? AND s.role_id = ? AND d.ends_at > ?",
            (grant.guild_id, grant.user_id, grant.role_id, now.timestamp()),
        ) as cursor:
            return await cursor.fetchone() is not None

    async def forget_ended_days(self, now: datetime) -> None:
        await self._db.execute(
            "UPDATE birthday_days SET month = NULL, day = NULL, ends_at = 0 "
            "WHERE ends_at > 0 AND ends_at <= ?",
            (now.timestamp(),),
        )

    async def held_roles(self) -> dict[RoleGrant, bool]:
        """Roles the bot gave out, and whether Discord confirmed each one."""
        async with self._db.execute(
            "SELECT guild_id, user_id, role_id, confirmed FROM held_roles"
        ) as cursor:
            return {RoleGrant(*row[:3]): bool(row[3]) for row in await cursor.fetchall()}

    async def record_role(self, grant: RoleGrant, confirmed: bool) -> None:
        await self._db.execute(
            "INSERT OR REPLACE INTO held_roles "
            "(guild_id, user_id, role_id, confirmed) VALUES (?, ?, ?, ?)",
            (grant.guild_id, grant.user_id, grant.role_id, int(confirmed)),
        )

    async def forget_role(self, grant: RoleGrant) -> None:
        await self._db.execute(
            "DELETE FROM held_roles WHERE guild_id = ? AND user_id = ? AND role_id = ?",
            (grant.guild_id, grant.user_id, grant.role_id),
        )
