import socket
from pathlib import Path

import pytest

from scripts import text

# Tests check the bot against a frozen copy of the wording, so that rewording
# lang/en.toml can't break them. This must run before the cogs are imported.
text.load(Path(__file__).with_name("wording.toml"))

from scripts.store import BirthdayStore  # noqa: E402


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
