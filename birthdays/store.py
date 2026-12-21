"""SQLite storage."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Self

import aiosqlite

from birthdays import migrations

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
-- Separate from birthdays so that removing and re-adding can't repeat a post.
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
    embed: bool = False
    embed_color: int | None = None
    role_id: int | None = None
    pictures: bool = False  # Whether members may have a picture in their card


SERVER_COLUMNS = (
    "s.guild_id, s.channel_id, s.timezone, s.message, s.belated_message, "
    "s.embed, s.embed_color, s.role_id, s.pictures"
)

BIRTHDAY_COLUMNS = "b.guild_id, b.user_id, b.month, b.day, b.timezone, b.set_at"


@dataclass(frozen=True)
class Birthday:
    guild_id: int
    user_id: int
    month: int
    day: int
    timezone: str | None
    set_at: datetime


@dataclass(frozen=True)
class RoleGrant:
    guild_id: int
    user_id: int
    role_id: int


def _server(row: tuple) -> Server:
    guild_id, channel_id, timezone, message, belated, embed, color, role_id, pictures = row
    return Server(
        guild_id, channel_id, timezone, message, belated, bool(embed), color, role_id,
        bool(pictures),
    )


def _birthday(row: tuple) -> Birthday:
    *fields, set_at = row
    return Birthday(*fields, datetime.fromtimestamp(set_at, UTC))


class BirthdayStore:
    def __init__(self, connection: aiosqlite.Connection) -> None:
        self._db = connection

    @classmethod
    async def open(cls, path: Path | str) -> Self:
        # Autocommit: every statement below is a complete transaction by itself.
        connection = await aiosqlite.connect(path, isolation_level=None)
        try:
            await migrations.prepare(connection, path)
            await connection.executescript(SCHEMA)
            await migrations.upgrade(connection)
        except BaseException:
            await connection.close()  # An open connection keeps the process alive.
            raise
        return cls(connection)

    async def close(self) -> None:
        await self._db.close()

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

    async def set_embed(
        self, guild_id: int, enabled: bool, color: int | None, pictures: bool | None = None
    ) -> None:
        """A color or pictures setting of None keeps the current one."""
        flag = None if pictures is None else int(pictures)
        await self._db.execute(
            "INSERT INTO servers (guild_id, embed, embed_color, pictures) "
            "VALUES (?, ?, ?, COALESCE(?, 0)) "
            "ON CONFLICT (guild_id) DO UPDATE SET embed = excluded.embed, "
            "embed_color = COALESCE(excluded.embed_color, embed_color), "
            "pictures = CASE WHEN ? IS NULL THEN pictures ELSE ? END",
            (guild_id, int(enabled), color, flag, flag, flag),
        )

    async def set_role(self, guild_id: int, role_id: int | None) -> None:
        await self._db.execute(
            "INSERT INTO servers (guild_id, role_id) VALUES (?, ?) "
            "ON CONFLICT (guild_id) DO UPDATE SET role_id = excluded.role_id",
            (guild_id, role_id),
        )

    async def save(self, birthday: Birthday) -> None:
        await self._db.execute(
            "INSERT OR REPLACE INTO birthdays "
            "(guild_id, user_id, month, day, timezone, set_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                birthday.guild_id,
                birthday.user_id,
                birthday.month,
                birthday.day,
                birthday.timezone,
                int(birthday.set_at.timestamp()),
            ),
        )

    async def get(self, guild_id: int, user_id: int) -> Birthday | None:
        async with self._db.execute(
            "SELECT guild_id, user_id, month, day, timezone, set_at "
            "FROM birthdays WHERE guild_id = ? AND user_id = ?",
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
        for table in ("birthdays", "announcements", "birthday_days", "birthday_pictures"):
            async with self._db.execute(
                f"DELETE FROM {table} WHERE guild_id = ? AND user_id = ?",
                (guild_id, user_id),
            ) as cursor:
                found = found or cursor.rowcount > 0
        return found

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
        This is one statement, so two uploads at once can't both squeeze in.
        """
        async with self._db.execute(
            "INSERT OR REPLACE INTO birthday_pictures (guild_id, user_id, filename, data) "
            "SELECT ?1, ?2, ?3, ?4 WHERE ?5 IS NULL OR ?5 >= LENGTH(?4) + ("
            "  SELECT COALESCE(SUM(LENGTH(data)), 0) FROM birthday_pictures"
            "  WHERE NOT (guild_id = ?1 AND user_id = ?2))",
            (guild_id, user_id, filename, data, limit),
        ) as cursor:
            return cursor.rowcount > 0

    async def get_picture(self, guild_id: int, user_id: int) -> tuple[str, bytes] | None:
        """A person's picture as its file name and bytes."""
        async with self._db.execute(
            "SELECT filename, data FROM birthday_pictures WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
        return (row[0], bytes(row[1])) if row else None

    async def picture_totals(self) -> tuple[int, int]:
        """How many pictures are saved, and the bytes they take."""
        async with self._db.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(data)), 0) FROM birthday_pictures"
        ) as cursor:
            count, size = await cursor.fetchone()
        return count, size

    async def remove_picture(self, guild_id: int, user_id: int) -> bool:
        async with self._db.execute(
            "DELETE FROM birthday_pictures WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ) as cursor:
            return cursor.rowcount > 0

    async def in_server(self, guild_id: int) -> list[Birthday]:
        async with self._db.execute(
            "SELECT guild_id, user_id, month, day, timezone, set_at "
            "FROM birthdays WHERE guild_id = ?",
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
        return [(_server(row[:-6]), _birthday(row[-6:])) for row in rows]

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
