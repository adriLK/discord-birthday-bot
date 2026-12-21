"""
Database upgrades.

The version is kept in SQLite's user_version. Never edit a migration that has
shipped. To change the schema, append a new one.
"""

import logging
import sqlite3
from datetime import datetime
from pathlib import Path

import aiosqlite

logger = logging.getLogger("discord_bot.migrations")

MIGRATIONS: tuple[tuple[str, ...], ...] = (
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
)

LATEST = len(MIGRATIONS)


async def schema_version(db: aiosqlite.Connection) -> int:
    async with db.execute("PRAGMA user_version") as cursor:
        return (await cursor.fetchone())[0]


async def prepare(db: aiosqlite.Connection, path: Path | str) -> None:
    """Refuse databases from newer code, and back up ones that are about to change."""
    version = await schema_version(db)
    if version > LATEST:
        raise RuntimeError(
            f"The database is version {version}, but this code only knows up to {LATEST}. "
            "Update the bot."
        )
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
    logger.info("Backed up the database to %s before upgrading it", backup.name)


async def upgrade(db: aiosqlite.Connection) -> None:
    """Apply whatever is missing, as a single transaction."""
    if await schema_version(db) == LATEST:
        return
    await db.execute("BEGIN IMMEDIATE")
    try:
        # Read again now that the lock is held, in case another process got here first.
        version = await schema_version(db)
        for statements in MIGRATIONS[version:]:
            for statement in statements:
                await db.execute(statement)
        await db.execute(f"PRAGMA user_version = {LATEST}")
        await db.execute("COMMIT")
    except BaseException:
        await db.execute("ROLLBACK")
        raise
