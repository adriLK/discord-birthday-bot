from conftest import put_picture
import asyncio
import sqlite3
from contextlib import closing

import pytest

from scripts import migrations
from scripts.store import SCHEMA, BirthdayStore, Server

# Exactly what the first release created. Don't update this when the schema changes.
VERSION_0 = """
CREATE TABLE servers (
    guild_id   INTEGER PRIMARY KEY,
    channel_id INTEGER,
    timezone   TEXT NOT NULL DEFAULT 'UTC'
);
CREATE TABLE birthdays (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    month    INTEGER NOT NULL,
    day      INTEGER NOT NULL,
    timezone TEXT,
    set_at   INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE announcements (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    year     INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id, year)
);
INSERT INTO servers VALUES (1, 9, 'Asia/Tokyo');
INSERT INTO birthdays VALUES (1, 2, 12, 20, 'Europe/Paris', 1796000000);
INSERT INTO birthdays VALUES (1, 3, 2, 29, NULL, 1796000001);
INSERT INTO announcements VALUES (1, 2, 2026);
"""


@pytest.fixture
def old(tmp_path):
    path = tmp_path / "birthdays.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(VERSION_0)
    return path


def query(path, sql):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(sql).fetchall()


def backups(path):
    return sorted(path.parent.glob("*.db.bak"))


async def reopen(path):
    store = await BirthdayStore.open(path)
    await store.close()


async def test_upgrade_keeps_every_row(old):
    tables = ("birthdays", "announcements")
    before = [query(old, f"SELECT * FROM {table}") for table in tables]
    await reopen(old)
    assert [query(old, f"SELECT * FROM {table}") for table in tables] == before
    assert query(old, "SELECT guild_id, channel_id, timezone FROM servers") == [
        (1, 9, "Asia/Tokyo")
    ]
    assert query(old, "PRAGMA user_version") == [(migrations.LATEST,)]


async def test_upgraded_servers_behave_as_before(old):
    store = await BirthdayStore.open(old)
    try:
        assert await store.server(1) == Server(1, 9, "Asia/Tokyo")
        assert len(await store.announceable()) == 2
        assert await store.with_role() == []
    finally:
        await store.close()


async def test_backup_is_the_untouched_original(old):
    original = query(old, "SELECT * FROM servers")
    await reopen(old)
    [backup] = backups(old)
    assert backup.name.startswith("birthdays.v0-")
    assert query(backup, "PRAGMA user_version") == [(0,)]
    assert query(backup, "SELECT * FROM servers") == original
    assert len(query(backup, "SELECT * FROM birthdays")) == 2


async def test_only_upgrades_once(old):
    for _ in range(3):
        await reopen(old)
    assert len(backups(old)) == 1


async def test_new_database_needs_no_backup(tmp_path):
    path = tmp_path / "birthdays.db"
    await reopen(path)
    assert backups(path) == []
    assert query(path, "PRAGMA user_version") == [(migrations.LATEST,)]


async def test_upgraded_and_new_databases_are_identical(old, tmp_path):
    new = tmp_path / "new.db"
    await reopen(old)
    await reopen(new)
    tables = (
        "servers", "birthdays", "announcements", "birthday_days", "held_roles",
        "birthday_pictures", "server_packs", "pack_announcements",
    )
    for table in tables:
        info = f"PRAGMA table_info({table})"
        assert query(old, info) == query(new, info)


async def test_failed_upgrade_changes_nothing(old, monkeypatch):
    schema = query(old, "SELECT sql FROM sqlite_master")
    broken = (migrations.MIGRATIONS[0] + ("THIS IS NOT SQL",),)
    monkeypatch.setattr(migrations, "MIGRATIONS", broken)
    with pytest.raises(sqlite3.OperationalError):
        await BirthdayStore.open(old)
    assert query(old, "SELECT sql FROM sqlite_master") == schema
    assert query(old, "PRAGMA user_version") == [(0,)]


async def test_failed_backup_prevents_the_upgrade(old, monkeypatch):
    real_connect = sqlite3.connect

    def no_backups(path, *args, **kwargs):
        if str(path).endswith(".bak"):
            raise sqlite3.OperationalError("disk full")
        return real_connect(path, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", no_backups)
    with pytest.raises(sqlite3.OperationalError, match="disk full"):
        await BirthdayStore.open(old)
    assert query(old, "PRAGMA user_version") == [(0,)]


async def test_refuses_a_newer_database(old):
    with closing(sqlite3.connect(old)) as db:
        db.execute("PRAGMA user_version = 99")
    with pytest.raises(RuntimeError, match="Update the bot"):
        await BirthdayStore.open(old)
    assert backups(old) == []


async def test_two_processes_upgrading_at_once(old):
    stores = await asyncio.gather(BirthdayStore.open(old), BirthdayStore.open(old))
    for store in stores:
        assert (await store.server(1)).channel_id == 9
        await store.close()


def test_base_schema_is_still_version_0():
    with closing(sqlite3.connect(":memory:")) as new, closing(
        sqlite3.connect(":memory:")
    ) as old:
        new.executescript(SCHEMA)
        old.executescript(VERSION_0)
        for table in ("servers", "birthdays", "announcements"):
            info = f"PRAGMA table_info({table})"
            assert new.execute(info).fetchall() == old.execute(info).fetchall()


def at_version(path, version):
    """A database as it was after that many migrations, on top of version 0."""
    with closing(sqlite3.connect(path)) as db:
        db.executescript(VERSION_0)
        for statements in migrations.MIGRATIONS[:version]:
            for statement in statements:
                db.execute(statement)
        db.execute(f"PRAGMA user_version = {version}")
        db.commit()


async def test_version_1_upgrades_and_keeps_its_settings(tmp_path):
    path = tmp_path / "birthdays.db"
    at_version(path, 1)
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE servers SET embed = 1, embed_color = 255")
        db.commit()

    store = await BirthdayStore.open(path)
    try:
        server = await store.server(1)
        assert (server.embed_color, server.pictures) == (255, False)
        await put_picture(store, 1, 2, "birthday.png", b"x")
        assert await store.get_picture(1, 2) == ("birthday.png", b"x")
    finally:
        await store.close()
    [backup] = backups(path)
    assert backup.name.startswith("birthdays.v1-")


async def test_server_wide_pictures_are_dropped_and_the_rest_kept(tmp_path):
    path = tmp_path / "birthdays.db"
    at_version(path, 3)
    with closing(sqlite3.connect(path)) as db:
        db.execute(
            "UPDATE servers SET embed = 1, embed_color = 255, role_id = 5, "
            "embed_image = 'https://cdn.test/a.png', embed_upload = 'banner.png'"
        )
        db.execute("INSERT INTO embed_images VALUES (1, x'0102')")
        db.commit()

    await reopen(path)

    columns = [row[1] for row in query(path, "PRAGMA table_info(servers)")]
    assert "embed_image" not in columns and "embed_upload" not in columns
    assert query(path, "SELECT 1 FROM sqlite_master WHERE name = 'embed_images'") == []
    assert query(path, "SELECT guild_id, embed_color, role_id, pictures FROM servers") == [
        (1, 255, 5, 0)
    ]
    assert len(query(path, "SELECT * FROM birthdays")) == 2


async def test_the_embed_setting_is_dropped_and_the_rest_kept(tmp_path):
    path = tmp_path / "birthdays.db"
    at_version(path, 4)
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE servers SET embed = 0, embed_color = 255, message = 'Hi', pictures = 1")
        db.commit()

    await reopen(path)

    columns = [row[1] for row in query(path, "PRAGMA table_info(servers)")]
    assert "embed" not in columns
    assert query(path, "SELECT guild_id, embed_color, message, pictures FROM servers") == [
        (1, 255, "Hi", 1)
    ]


async def test_pictures_move_out_of_the_database_into_files(tmp_path):
    path = tmp_path / "birthdays.db"
    at_version(path, 5)
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO birthday_pictures VALUES (1, 2, 'birthday.png', x'89504e47')")
        db.execute("INSERT INTO birthday_pictures VALUES (1, 3, 'birthday.gif', x'474946383961')")
        db.execute("INSERT INTO birthday_pictures VALUES (9, 2, 'birthday.webp', x'52494646')")
        db.commit()

    store = await BirthdayStore.open(path)
    try:
        assert await store.get_picture(1, 2) == ("birthday.png", bytes.fromhex("89504e47"))
        assert await store.get_picture(1, 3) == ("birthday.gif", bytes.fromhex("474946383961"))
        assert await store.get_picture(9, 2) == ("birthday.webp", bytes.fromhex("52494646"))
        assert await store.picture_totals() == (3, 4 + 6 + 4)
    finally:
        await store.close()

    pictures = tmp_path / "pictures"
    assert sorted(p.relative_to(pictures).as_posix() for p in pictures.rglob("*.*")) == [
        "1/2.png", "1/3.gif", "9/2.webp",
    ]
    columns = [row[1] for row in query(path, "PRAGMA table_info(birthday_pictures)")]
    assert columns == ["guild_id", "user_id", "filename", "size"]
    # The backup is the database as it was, pictures included.
    [backup] = backups(path)
    assert backup.name.startswith("birthdays.v5-")
    assert len(query(backup, "SELECT data FROM birthday_pictures")) == 3


async def test_a_failed_picture_move_changes_nothing_in_the_database(tmp_path, monkeypatch):
    path = tmp_path / "birthdays.db"
    at_version(path, 5)
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO birthday_pictures VALUES (1, 2, 'birthday.png', x'89504e47')")
        db.commit()

    def fail(temp, final):
        raise OSError("disk full")

    monkeypatch.setattr(migrations.picture_files, "finish", fail)
    with pytest.raises(OSError):
        await BirthdayStore.open(path)
    assert query(path, "PRAGMA user_version") == [(5,)]
    assert query(path, "SELECT data FROM birthday_pictures") == [(bytes.fromhex("89504e47"),)]
