import socket

import pytest

from scripts.store import BirthdayStore


@pytest.fixture(autouse=True)
def no_internet(monkeypatch):
    """No test may reach real Discord, or anything else that isn't local."""
    real = socket.getaddrinfo

    def local_only(host, *args, **kwargs):
        if host not in (None, "127.0.0.1", "localhost", b"127.0.0.1"):
            raise OSError(f"Tests can't use the internet: {host!r}")
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", local_only)


@pytest.fixture
async def store():
    store = await BirthdayStore.open(":memory:")
    yield store
    await store.close()


async def put_picture(store, guild_id, user_id, filename, data, limit=None):
    """Save a picture, giving the person a birthday first if they have none."""
    from datetime import UTC, datetime

    from scripts.store import Birthday

    if await store.get(guild_id, user_id) is None:
        await store.save(Birthday(guild_id, user_id, 1, 1, None, datetime(2025, 1, 1, tzinfo=UTC)))
    return await store.set_picture(guild_id, user_id, filename, data, limit)
