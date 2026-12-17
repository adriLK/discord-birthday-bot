import asyncio
from datetime import UTC, date, datetime

import pytest

from birthdays.store import Birthday, BirthdayStore, Server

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
