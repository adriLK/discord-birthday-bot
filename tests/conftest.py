import socket

import pytest

from birthdays.store import BirthdayStore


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
