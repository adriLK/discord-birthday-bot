from conftest import put_picture
import asyncio
from pathlib import Path

import pytest

from scripts import picture_files
from scripts.store import BirthdayStore


@pytest.fixture
async def stored(tmp_path):
    """A store on a real folder, so that the files can be looked at."""
    store = await BirthdayStore.open(tmp_path / "users.db")
    yield store, tmp_path / "pictures"
    await store.close()


def files(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)).replace("\\", "/") for p in root.rglob("*") if p.is_file())


async def test_pictures_are_files_named_by_server_and_person(stored):
    store, root = stored
    await put_picture(store, 10, 20, "birthday.png", b"png bytes")
    await put_picture(store, 10, 21, "birthday.gif", b"gif bytes")
    await put_picture(store, 11, 20, "birthday.webp", b"webp bytes")
    assert files(root) == ["10/20.png", "10/21.gif", "11/20.webp"]
    assert (root / "10" / "20.png").read_bytes() == b"png bytes"


async def test_the_database_keeps_no_picture_bytes(stored):
    store, root = stored
    await put_picture(store, 1, 2, "birthday.png", b"SECRETBYTES" * 50)
    columns = [row[1] async for row in await store._db.execute("PRAGMA table_info(birthday_pictures)")]
    assert columns == ["guild_id", "user_id", "filename", "size"]
    async with store._db.execute("SELECT * FROM birthday_pictures") as cursor:
        assert await cursor.fetchall() == [(1, 2, "birthday.png", 550)]


async def test_pictures_survive_closing_and_reopening(tmp_path):
    first = await BirthdayStore.open(tmp_path / "users.db")
    await put_picture(first, 1, 2, "birthday.png", b"data")
    await first.close()
    second = await BirthdayStore.open(tmp_path / "users.db")
    try:
        assert await second.get_picture(1, 2) == ("birthday.png", b"data")
    finally:
        await second.close()


async def test_a_picture_of_another_kind_replaces_the_old_file(stored):
    store, root = stored
    await put_picture(store, 1, 2, "birthday.png", b"old")
    await put_picture(store, 1, 2, "birthday.gif", b"new")
    assert files(root) == ["1/2.gif"]
    assert await store.get_picture(1, 2) == ("birthday.gif", b"new")


async def test_the_same_kind_is_replaced_in_place(stored):
    store, root = stored
    await put_picture(store, 1, 2, "birthday.png", b"old")
    await put_picture(store, 1, 2, "birthday.png", b"newer")
    assert files(root) == ["1/2.png"]
    assert await store.get_picture(1, 2) == ("birthday.png", b"newer")


async def test_removing_deletes_the_file_and_the_empty_server_folder_goes_at_startup(tmp_path):
    store = await BirthdayStore.open(tmp_path / "users.db")
    await put_picture(store, 1, 2, "birthday.png", b"x")
    assert await store.remove_picture(1, 2)
    assert files(tmp_path / "pictures") == []
    assert not await store.remove_picture(1, 2)
    await store.close()
    store = await BirthdayStore.open(tmp_path / "users.db")
    await store.close()
    assert not (tmp_path / "pictures" / "1").exists()


async def test_removing_a_birthday_or_purging_deletes_the_file(stored):
    store, root = stored
    await put_picture(store, 1, 2, "birthday.png", b"x")
    await put_picture(store, 1, 3, "birthday.png", b"y")
    await store.remove(1, 2)
    assert files(root) == ["1/3.png"]
    assert await store.purge(1, 3)
    assert files(root) == []


async def test_a_refused_picture_leaves_no_file_behind(stored):
    store, root = stored
    await put_picture(store, 1, 2, "birthday.png", b"x" * 90, limit=100)
    assert not await put_picture(store, 1, 3, "birthday.png", b"y" * 20, limit=100)
    assert files(root) == ["1/2.png"]


async def test_a_file_that_cannot_be_put_in_place_leaves_no_row(stored, monkeypatch):
    store, root = stored

    def fail(temp, final):
        raise OSError("disk full")

    monkeypatch.setattr(picture_files, "finish", fail)
    with pytest.raises(OSError):
        await put_picture(store, 1, 2, "birthday.png", b"x")
    assert await store.picture_totals() == (0, 0)
    assert files(root) == []


async def test_a_missing_file_means_no_picture(stored, caplog):
    store, root = stored
    await put_picture(store, 1, 2, "birthday.png", b"x")
    (root / "1" / "2.png").unlink()
    assert await store.get_picture(1, 2) is None
    assert "is missing" in caplog.text


@pytest.mark.parametrize("name", ["birthday.exe", "birthday", "../x.png.exe", "birthday.svg"])
async def test_only_picture_types_are_accepted(stored, name):
    store, root = stored
    with pytest.raises(ValueError):
        await put_picture(store, 1, 2, name, b"x")
    assert files(root) == []


def test_paths_cannot_leave_the_pictures_folder(tmp_path):
    path = picture_files.path_for(tmp_path, 1, 2, "../../evil.png")
    assert path == tmp_path / "1" / "2.png"
    with pytest.raises(ValueError):
        picture_files.path_for(tmp_path, "../x", 2, "a.png")


async def test_startup_deletes_leftovers_but_not_other_files(tmp_path, caplog):
    store = await BirthdayStore.open(tmp_path / "users.db")
    await put_picture(store, 1, 2, "birthday.png", b"keep")
    await store.close()
    root = tmp_path / "pictures"
    (root / "1" / "9.png").write_bytes(b"orphan")  # No row refers to it.
    (root / "1" / f"3.{'a' * 32}.tmp").write_bytes(b"unfinished")
    (root / "7").mkdir()
    (root / "7" / "5.gif").write_bytes(b"orphan in a folder of its own")
    (root / "1" / "notes.txt").write_text("not ours")
    (root / "readme.txt").write_text("not ours")

    caplog.set_level("INFO", logger="discord_bot.store")
    store = await BirthdayStore.open(tmp_path / "users.db")
    await store.close()

    assert files(root) == ["1/2.png", "1/notes.txt", "readme.txt"]
    assert "Deleted 3 leftover" in caplog.text


async def test_startup_warns_about_rows_without_files(tmp_path, caplog):
    store = await BirthdayStore.open(tmp_path / "users.db")
    await put_picture(store, 1, 2, "birthday.png", b"x")
    await store.close()
    (tmp_path / "pictures" / "1" / "2.png").unlink()
    store = await BirthdayStore.open(tmp_path / "users.db")
    await store.close()
    assert "1 saved picture(s) have no file" in caplog.text


async def test_a_database_in_memory_cleans_up_after_itself():
    store = await BirthdayStore.open(":memory:")
    folder = Path(store._pictures)
    await put_picture(store, 1, 2, "birthday.png", b"x")
    assert folder.exists()
    await store.close()
    assert not folder.exists()


async def test_two_saves_for_one_person_at_once_leave_matching_row_and_file(stored):
    store, root = stored
    await asyncio.gather(
        *(put_picture(store, 1, 2, f"birthday.{kind}", bytes([n]) * (n + 1))
          for n, kind in enumerate(["png", "gif", "webp", "jpg", "png"]))
    )
    [name] = files(root)
    filename, data = await store.get_picture(1, 2)
    assert name == f"1/2.{filename.split('.')[1]}"
    assert await store.picture_totals() == (1, len(data))
