from unittest.mock import AsyncMock

import pytest

import bot


def test_missing_token_has_a_clear_message(monkeypatch):
    monkeypatch.setattr(bot, "load_dotenv", lambda path: None)  # Never read the real .env.
    monkeypatch.delenv("TOKEN", raising=False)
    with pytest.raises(SystemExit, match="TOKEN is not set"):
        bot.main()


async def test_failed_sync_still_closes_the_database(tmp_path, monkeypatch):
    client = bot.DiscordBot(tmp_path / "test.db")
    await client._async_setup_hook()
    monkeypatch.setattr(client.tree, "sync", AsyncMock(side_effect=RuntimeError("no")))
    with pytest.raises(RuntimeError):
        await client.setup_hook()
    await client.close()
    with pytest.raises(ValueError):  # Using a closed connection.
        await client.store.server(1)


def test_only_the_guilds_intent():
    assert bot.DiscordBot().intents.value == 1
