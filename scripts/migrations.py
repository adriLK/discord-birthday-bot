"""
Database upgrades.

The version is kept in SQLite's user_version. Never edit a migration that has
shipped. To change the schema, append a new one.
"""

import logging
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path

import aiosqlite

from scripts import picture_files
from scripts.text import t

logger = logging.getLogger("discord_bot.migrations")

# A step is SQL, or a function that is given the connection and the pictures folder.
Step = str | Callable[[aiosqlite.Connection, Path], Awaitable[None]]


async def _write_pictures_as_files(db: aiosqlite.Connection, pictures: Path) -> None:
    """Migration 6: take each picture out of the database and save it as a file."""
    async with db.execute("SELECT guild_id, user_id, filename FROM birthday_pictures") as cursor:
        rows = await cursor.fetchall()
    for guild_id, user_id, filename in rows:
        # One at a time, so that all the pictures are never in memory together.
        async with db.execute(
            "SELECT data FROM birthday_pictures WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ) as cursor:
            [data] = await cursor.fetchone()
        final = picture_files.path_for(pictures, guild_id, user_id, filename)
        temp = picture_files.write_unfinished(final, bytes(data))
        picture_files.finish(temp, final)
    if rows:
        logger.info(t("terminal.storage.moved", count=len(rows), folder=pictures))


MIGRATIONS: tuple[tuple[Step, ...], ...] = (
    # 1: custom messages, embeds and the birthday role.
    (
        "ALTER TABLE servers ADD COLUMN message TEXT",  # NULL is the default wording
        "ALTER TABLE servers ADD COLUMN belated_message TEXT",
        "ALTER TABLE servers ADD COLUMN embed INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE servers ADD COLUMN embed_color INTEGER",
        "ALTER TABLE servers ADD COLUMN role_id INTEGER",
        # One role day per person per year, fixed when it starts so that changing
        # time zone can't stretch it. The date is blanked once the day is over.
        """
        CREATE TABLE birthday_days (
            guild_id INTEGER NOT NULL,
            user_id  INTEGER NOT NULL,
            year     INTEGER NOT NULL,
            month    INTEGER,
            day      INTEGER,
            ends_at  INTEGER NOT NULL,
            PRIMARY KEY (guild_id, user_id, year)
        )
        """,
        "CREATE INDEX birthday_days_ends_at ON birthday_days (ends_at)",
        # Only roles the bot gave out, so it never removes one given by a person.
        # Written before the role is added, so a crash can't make one permanent.
        """
        CREATE TABLE held_roles (
            guild_id  INTEGER NOT NULL,
            user_id   INTEGER NOT NULL,
            role_id   INTEGER NOT NULL,
            confirmed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (guild_id, user_id, role_id)
        )
        """,
    ),
    # 2: a server-wide image under the embed's message (replaced in 4).
    ("ALTER TABLE servers ADD COLUMN embed_image TEXT",),
    # 3: a server-wide uploaded picture (replaced in 4).
    (
        "ALTER TABLE servers ADD COLUMN embed_upload TEXT",  # The file name
        "CREATE TABLE embed_images (guild_id INTEGER PRIMARY KEY, data BLOB NOT NULL)",
    ),
    # 4: the picture belongs to a person, not the server, so 2 and 3 are undone. A
    # server only chooses whether members may have one. Pictures are in their own
    # table, so reading a server's settings or a birthday never loads one.
    (
        "ALTER TABLE servers DROP COLUMN embed_image",
        "ALTER TABLE servers DROP COLUMN embed_upload",
        "DROP TABLE embed_images",
        "ALTER TABLE servers ADD COLUMN pictures INTEGER NOT NULL DEFAULT 0",
        """
        CREATE TABLE birthday_pictures (
            guild_id INTEGER NOT NULL,
            user_id  INTEGER NOT NULL,
            filename TEXT NOT NULL,
            data     BLOB NOT NULL,
            PRIMARY KEY (guild_id, user_id)
        )
        """,
    ),
    # 5: announcements are always cards, so there is no setting for it.
    ("ALTER TABLE servers DROP COLUMN embed",),
    # 6: pictures are files, so the database only keeps their names and sizes. The
    # backup made before this upgrade still has them all, as it was.
    (
        "ALTER TABLE birthday_pictures ADD COLUMN size INTEGER NOT NULL DEFAULT 0",
        "UPDATE birthday_pictures SET size = LENGTH(data)",
        _write_pictures_as_files,
        "ALTER TABLE birthday_pictures DROP COLUMN data",
    ),
    # 7: birthday packs. The packs are files of their own; this is only which
    # servers have each one on, and what has been posted.
    (
        """
        CREATE TABLE server_packs (
            guild_id   INTEGER NOT NULL,
            pack_id    TEXT NOT NULL,
            enabled_at INTEGER NOT NULL,  -- So birthdays already past aren't announced
            PRIMARY KEY (guild_id, pack_id)
        )
        """,
        # Kept when a pack is turned off, so turning it on again can't repeat a post.
        """
        CREATE TABLE pack_announcements (
            guild_id INTEGER NOT NULL,
            pack_id  TEXT NOT NULL,
            entry_id TEXT NOT NULL,
            year     INTEGER NOT NULL,
            PRIMARY KEY (guild_id, pack_id, entry_id, year)
        )
        """,
    ),
    # 8: a server's own wording for the birthday message. NULL is the built-in one.
    (
        "ALTER TABLE servers ADD COLUMN default_message TEXT",
        "ALTER TABLE servers ADD COLUMN default_belated TEXT",
    ),
    # 9: whether a pack's days follow the server's time zone instead of its own.
    ("ALTER TABLE server_packs ADD COLUMN server_zone INTEGER NOT NULL DEFAULT 0",),
)

LATEST = len(MIGRATIONS)


async def schema_version(db: aiosqlite.Connection) -> int:
    async with db.execute("PRAGMA user_version") as cursor:
        return (await cursor.fetchone())[0]


async def prepare(db: aiosqlite.Connection, path: Path | str) -> None:
    """Refuse databases from newer code, and back up ones that are about to change."""
    version = await schema_version(db)
    if version > LATEST:
        raise RuntimeError(t("terminal.database.too_new", version=version, latest=LATEST))
    if version == LATEST:
        return
    async with db.execute("SELECT 1 FROM sqlite_master WHERE name = 'servers'") as cursor:
        if await cursor.fetchone() is None:
            return  # A new database has nothing to lose.

    path = Path(path)
    stamp = f"{datetime.now():%Y%m%d-%H%M%S-%f}"
    backup = path.with_name(f"{path.stem}.v{version}-{stamp}.db.bak")
    target = sqlite3.connect(backup, check_same_thread=False)
    try:
        await db.backup(target)
    finally:
        target.close()
    logger.info(t("terminal.database.backed_up", file=backup.name))


async def upgrade(db: aiosqlite.Connection, pictures: Path) -> None:
    """
    Apply whatever is missing, as a single transaction. Files written along the way
    can't be rolled back, but writing them again is harmless.
    """
    if await schema_version(db) == LATEST:
        return
    await db.execute("BEGIN IMMEDIATE")
    try:
        # Read again now that the lock is held, in case another process got here first.
        version = await schema_version(db)
        for statements in MIGRATIONS[version:]:
            for step in statements:
                if isinstance(step, str):
                    await db.execute(step)
                else:
                    await step(db, pictures)
        await db.execute(f"PRAGMA user_version = {LATEST}")
        await db.execute("COMMIT")
    except BaseException:
        await db.execute("ROLLBACK")
        raise
