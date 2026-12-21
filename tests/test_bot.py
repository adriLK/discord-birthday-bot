from conftest import put_picture
from unittest.mock import AsyncMock

import pytest

import bot
from scripts.config import Config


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


async def test_startup_reports_the_size_of_saved_pictures(tmp_path, monkeypatch, caplog):
    path = tmp_path / "test.db"
    first = await bot.BirthdayStore.open(path)
    await put_picture(first, 1, 2, "birthday.png", b"x" * (3 * 1024 * 1024 // 2))
    await first.close()

    client = bot.DiscordBot(path)
    await client._async_setup_hook()
    monkeypatch.setattr(client.tree, "sync", AsyncMock(return_value=[]))
    with caplog.at_level("INFO", logger="discord_bot"):
        await client.setup_hook()
    await client.close()
    assert "Birthday pictures: 1 saved picture, 1.50 MB of the 1.00 GB limit (0%)" in caplog.text
    assert "WARNING" not in caplog.text


async def test_startup_warns_when_pictures_are_nearly_filling_the_limit(
    tmp_path, monkeypatch, caplog
):
    path = tmp_path / "test.db"
    first = await bot.BirthdayStore.open(path)
    await put_picture(first, 1, 2, "birthday.png", b"x" * 900)
    await first.close()

    client = bot.DiscordBot(path, Config(picture_storage_gb=1000 / 1024**3, warn_at_percent=80))
    await client._async_setup_hook()
    monkeypatch.setattr(client.tree, "sync", AsyncMock(return_value=[]))
    with caplog.at_level("INFO", logger="discord_bot"):
        await client.setup_hook()
    await client.close()
    assert "90% full" in caplog.text


def test_a_broken_config_file_stops_the_bot_with_a_clear_message(tmp_path, monkeypatch):
    broken = tmp_path / "config.toml"
    broken.write_text("picture_storage_gb = 'lots'\n", encoding="utf-8")
    monkeypatch.setattr(bot, "load_dotenv", lambda path: None)
    monkeypatch.setattr(bot, "CONFIG_PATH", broken)
    monkeypatch.setenv("TOKEN", "x")
    with pytest.raises(SystemExit, match="picture_storage_gb"):
        bot.main()


def test_starting_makes_a_config_file_with_the_defaults(tmp_path, monkeypatch, capsys):
    path = tmp_path / "config.toml"
    monkeypatch.setattr(bot, "load_dotenv", lambda path: None)
    monkeypatch.setattr(bot, "CONFIG_PATH", path)
    monkeypatch.delenv("TOKEN", raising=False)
    with pytest.raises(SystemExit, match="TOKEN is not set"):
        bot.main()
    assert bot.load_config(path) == Config()
    assert "Made config.toml" in capsys.readouterr().out


def test_starting_keeps_an_existing_config_file(tmp_path, monkeypatch, capsys):
    path = tmp_path / "config.toml"
    path.write_text("picture_storage_gb = 5\n", encoding="utf-8")
    monkeypatch.setattr(bot, "load_dotenv", lambda path: None)
    monkeypatch.setattr(bot, "CONFIG_PATH", path)
    monkeypatch.delenv("TOKEN", raising=False)
    with pytest.raises(SystemExit, match="TOKEN is not set"):
        bot.main()
    assert path.read_text(encoding="utf-8") == "picture_storage_gb = 5\n"
    assert "Made" not in capsys.readouterr().out


def test_the_database_lives_in_the_birthdays_folder():
    assert bot.DATABASE_PATH.parent.name == "birthdays"
    assert bot.DATABASE_PATH.name == "users.db"
    assert bot.DATABASE_PATH.parent.parent == bot.Path(bot.__file__).parent


async def test_startup_makes_the_database_folder(tmp_path, monkeypatch):
    path = tmp_path / "birthdays" / "users.db"
    client = bot.DiscordBot(path)
    await client._async_setup_hook()
    monkeypatch.setattr(client.tree, "sync", AsyncMock(return_value=[]))
    await client.setup_hook()
    await client.close()
    assert path.exists()


def test_only_the_guilds_intent():
    assert bot.DiscordBot().intents.value == 1
