"""SQLite storage."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Self

import aiosqlite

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


@dataclass(frozen=True)
class Birthday:
    guild_id: int
    user_id: int
    month: int
    day: int
    timezone: str | None
    set_at: datetime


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
            await connection.executescript(SCHEMA)
        except BaseException:
            await connection.close()  # An open connection keeps the process alive.
            raise
        return cls(connection)

    async def close(self) -> None:
        await self._db.close()

    async def server(self, guild_id: int) -> Server:
        async with self._db.execute(
            "SELECT guild_id, channel_id, timezone FROM servers WHERE guild_id = ?",
            (guild_id,),
        ) as cursor:
            row = await cursor.fetchone()
        return Server(*row) if row else Server(guild_id)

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
        async with self._db.execute(
            "SELECT s.guild_id, s.channel_id, s.timezone, "
            "b.guild_id, b.user_id, b.month, b.day, b.timezone, b.set_at "
            "FROM birthdays b JOIN servers s USING (guild_id) "
            "WHERE s.channel_id IS NOT NULL"
        ) as cursor:
            rows = await cursor.fetchall()
        return [(Server(*row[:3]), _birthday(row[3:])) for row in rows]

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
