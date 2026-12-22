from conftest import put_picture
import asyncio
from datetime import UTC, date, datetime

import pytest

from scripts.store import Birthday, BirthdayStore, Server

SAVED = datetime(2026, 12, 1, tzinfo=UTC)
DAY = date(2026, 12, 20)
BIRTHDAY = Birthday(1, 2, 12, 20, "Asia/Tokyo", SAVED)


async def test_defaults(store):
    assert await store.server(1) == Server(1, None, "UTC")


async def test_settings_do_not_overwrite_each_other(store):
    await store.set_timezone(1, "Asia/Tokyo")
    await store.set_channel(1, 9)
    assert await store.server(1) == Server(1, 9, "Asia/Tokyo")
    await store.set_timezone(1, "Europe/Paris")
    assert await store.server(1) == Server(1, 9, "Europe/Paris")


async def test_round_trip(store):
    await store.save(BIRTHDAY)
    assert await store.get(1, 2) == BIRTHDAY


async def test_servers_are_separate(store):
    await store.save(BIRTHDAY)
    assert await store.get(99, 2) is None
    assert await store.in_server(99) == []
    assert not await store.remove(99, 2)
    assert await store.get(1, 2) == BIRTHDAY


async def test_only_servers_with_a_channel_are_announceable(store):
    await store.save(BIRTHDAY)
    await store.set_timezone(1, "Asia/Tokyo")
    assert await store.announceable() == []
    await store.set_channel(1, 9)
    assert await store.announceable() == [(Server(1, 9, "Asia/Tokyo"), BIRTHDAY)]


async def test_full_size_discord_ids(store):
    big = 9_007_199_254_740_993_123  # Too big for a float to hold exactly.
    await store.save(Birthday(big, big, 1, 1, None, SAVED))
    assert (await store.get(big, big)).user_id == big


async def test_only_one_claim_wins(store):
    results = await asyncio.gather(*(store.claim(BIRTHDAY, DAY) for _ in range(20)))
    assert results.count(True) == 1


async def test_release_allows_a_retry(store):
    assert await store.claim(BIRTHDAY, DAY)
    await store.release(BIRTHDAY, DAY)
    assert await store.claim(BIRTHDAY, DAY)


async def test_remove_keeps_the_announcement_record(store):
    await store.save(BIRTHDAY)
    await store.claim(BIRTHDAY, DAY)
    assert await store.remove(1, 2)
    assert await store.was_announced(BIRTHDAY, DAY)


async def test_picture_round_trip(store):
    assert await store.get_picture(1, 2) is None
    await put_picture(store, 1, 2, "birthday.png", b"\x00\xffdata")
    assert await store.get_picture(1, 2) == ("birthday.png", b"\x00\xffdata")


async def test_picture_is_replaced_and_belongs_to_one_person_in_one_server(store):
    await put_picture(store, 1, 2, "birthday.png", b"one")
    await put_picture(store, 1, 2, "birthday.gif", b"two")
    await put_picture(store, 1, 3, "birthday.png", b"other person")
    await put_picture(store, 9, 2, "birthday.png", b"other server")
    assert await store.get_picture(1, 2) == ("birthday.gif", b"two")
    assert await store.remove_picture(1, 2)
    assert not await store.remove_picture(1, 2)
    assert await store.get_picture(1, 3) == ("birthday.png", b"other person")
    assert await store.get_picture(9, 2) == ("birthday.png", b"other server")


async def test_picture_totals(store):
    assert await store.picture_totals() == (0, 0)
    await put_picture(store, 1, 2, "birthday.png", b"x" * 100)
    await put_picture(store, 1, 3, "birthday.png", b"x" * 50)
    await put_picture(store, 9, 2, "birthday.png", b"x" * 25)
    assert await store.picture_totals() == (3, 175)
    await store.remove_picture(1, 2)
    assert await store.picture_totals() == (2, 75)


async def test_picture_limit_refuses_what_would_not_fit(store):
    assert await put_picture(store, 1, 2, "a.png", b"x" * 60, limit=100)
    assert not await put_picture(store, 1, 3, "a.png", b"x" * 41, limit=100)
    assert await store.get_picture(1, 3) is None
    assert await put_picture(store, 1, 3, "a.png", b"x" * 40, limit=100)  # Exactly full.
    assert await store.picture_totals() == (2, 100)
    assert not await put_picture(store, 1, 4, "a.png", b"x", limit=100)


async def test_replacing_a_picture_does_not_count_the_old_one_twice(store):
    await put_picture(store, 1, 2, "a.png", b"x" * 80, limit=100)
    assert await put_picture(store, 1, 2, "a.gif", b"y" * 100, limit=100)
    assert await store.get_picture(1, 2) == ("a.gif", b"y" * 100)


async def test_a_refused_replacement_keeps_the_old_picture(store):
    await put_picture(store, 1, 2, "a.png", b"old", limit=100)
    await put_picture(store, 1, 3, "a.png", b"x" * 90, limit=100)
    assert not await put_picture(store, 1, 2, "a.png", b"y" * 11, limit=100)
    assert await store.get_picture(1, 2) == ("a.png", b"old")


async def test_uploads_at_once_cannot_both_squeeze_in(store):
    results = await asyncio.gather(
        *(put_picture(store, 1, user, "a.png", b"x" * 40, limit=100) for user in range(5))
    )
    assert sum(results) == 2
    assert (await store.picture_totals())[1] == 80


async def test_removing_a_birthday_removes_the_picture(store):
    await store.save(BIRTHDAY)
    await put_picture(store, 1, 2, "birthday.png", b"x")
    assert await store.remove(1, 2)
    assert await store.get_picture(1, 2) is None


async def test_purge_removes_the_picture_but_not_other_peoples(store):
    await put_picture(store, 1, 2, "birthday.png", b"x")
    await put_picture(store, 1, 3, "birthday.png", b"y")
    assert await store.purge(1, 2)
    assert await store.get_picture(1, 2) is None
    assert await store.get_picture(1, 3) is not None


async def test_pictures_setting_defaults_off_and_can_be_kept_or_changed(store):
    assert (await store.server(1)).pictures is False
    await store.set_embed(1, None, True)
    await store.set_embed(1, 0x123456)  # None keeps the setting.
    server = await store.server(1)
    assert (server.embed_color, server.pictures) == (0x123456, True)
    await store.set_embed(1, None, False)
    assert (await store.server(1)).pictures is False


async def test_the_picture_is_not_loaded_with_the_birthday_or_server(store):
    await put_picture(store, 1, 2, "birthday.png", b"SECRETBYTES" * 100)
    await store.set_channel(1, 9)
    await store.save(BIRTHDAY)
    [(server, birthday)] = await store.announceable()
    assert b"SECRETBYTES" not in (repr(server) + repr(birthday)).encode()


async def test_data_survives_reopening(tmp_path):
    first = await BirthdayStore.open(tmp_path / "test.db")
    await first.save(BIRTHDAY)
    await first.claim(BIRTHDAY, DAY)
    await first.close()

    second = await BirthdayStore.open(tmp_path / "test.db")
    try:
        assert await second.get(1, 2) == BIRTHDAY
        assert not await second.claim(BIRTHDAY, DAY)
    finally:
        await second.close()


async def test_two_connections_cannot_both_claim(tmp_path):
    first = await BirthdayStore.open(tmp_path / "test.db")
    second = await BirthdayStore.open(tmp_path / "test.db")
    try:
        results = await asyncio.gather(first.claim(BIRTHDAY, DAY), second.claim(BIRTHDAY, DAY))
        assert sorted(results) == [False, True]
    finally:
        await first.close()
        await second.close()


async def test_corrupt_database_fails_without_hanging(tmp_path):
    path = tmp_path / "test.db"
    path.write_bytes(b"not a database" * 200)
    with pytest.raises(Exception, match="not a database"):
        await BirthdayStore.open(path)


async def test_every_field_survives_a_round_trip(tmp_path):
    """Catches a field added to Server or Birthday without a column, or the reverse."""
    store = await BirthdayStore.open(tmp_path / "birthdays.db")
    server = Server(1, 2, "Asia/Tokyo", "a", "b", 3, 4, True, "c", "d")
    birthday = Birthday(1, 5, 6, 7, "Europe/Paris", datetime(2026, 1, 2, tzinfo=UTC))
    try:
        await store.set_channel(1, server.channel_id)
        await store.set_timezone(1, server.timezone)
        await store.set_messages(1, server.message, server.belated_message)
        await store.set_embed(1, server.embed_color, server.pictures)
        await store.set_role(1, server.role_id)
        await store.set_default_messages(1, server.default_message, server.default_belated)
        await store.save(birthday)
        assert await store.server(1) == server
        assert await store.get(1, 5) == birthday
        assert await store.in_server(1) == [birthday]
        assert await store.announceable() == [(server, birthday)]
    finally:
        await store.close()
