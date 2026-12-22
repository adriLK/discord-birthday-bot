from conftest import put_picture
import logging

import pytest

from scripts import storage
from scripts.config import GB, Config, ConfigError, create_if_missing, default_file, load


def write(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_file_means_the_defaults(tmp_path):
    assert load(tmp_path / "config.toml") == Config(1.0, 80)


def test_values_are_read(tmp_path):
    config = load(write(tmp_path, "picture_storage_gb = 2.5\nwarn_at_percent = 90\n"))
    assert config == Config(2.5, 90)
    assert config.picture_limit == int(2.5 * GB)
    assert config.picture_warning == int(2.5 * GB) * 90 // 100


def test_an_empty_file_means_the_defaults(tmp_path):
    assert load(write(tmp_path, "# nothing here\n")) == Config()


def test_whole_gigabytes_are_accepted(tmp_path):
    assert load(write(tmp_path, "picture_storage_gb = 3\n")).picture_limit == 3 * GB


@pytest.mark.parametrize(
    "text, mentions",
    [
        ("picture_storage_gb = 0", "picture_storage_gb"),
        ("picture_storage_gb = -1", "picture_storage_gb"),
        ("picture_storage_gb = 'lots'", "picture_storage_gb"),
        ("picture_storage_gb = true", "picture_storage_gb"),
        ("picture_storage_gb = 1e12", "picture_storage_gb"),
        ("warn_at_percent = 0", "warn_at_percent"),
        ("warn_at_percent = 101", "warn_at_percent"),
        ("warn_at_percent = 80.5", "warn_at_percent"),
        ("warn_at_percent = true", "warn_at_percent"),
        ("picture_storage = 1", "picture_storage"),  # A typo is caught, not ignored.
        ("picture_storage_gb = ", "isn't valid"),
    ],
)
def test_bad_values_are_explained(tmp_path, text, mentions):
    with pytest.raises(ConfigError, match=mentions):
        load(write(tmp_path, text))


def test_the_generated_file_holds_the_defaults(tmp_path):
    assert load(write(tmp_path, default_file())) == Config()


def test_a_missing_file_is_created_with_the_defaults(tmp_path):
    path = tmp_path / "config.toml"
    assert create_if_missing(path)
    assert path.read_text(encoding="utf-8") == default_file()
    assert "picture_storage_gb = 1\n" in default_file()
    assert "warn_at_percent = 80\n" in default_file()


def test_an_existing_file_is_never_overwritten(tmp_path):
    path = write(tmp_path, "picture_storage_gb = 7\n")
    assert not create_if_missing(path)
    assert path.read_text(encoding="utf-8") == "picture_storage_gb = 7\n"


def test_a_folder_that_cannot_be_written_does_not_stop_the_bot(tmp_path, caplog):
    path = tmp_path / "no such folder" / "config.toml"
    assert not create_if_missing(path)
    assert "defaults are used" in caplog.text
    assert load(path) == Config()


def test_a_file_that_cannot_be_read_is_explained(tmp_path):
    with pytest.raises(ConfigError, match="Couldn't read"):
        load(tmp_path)  # A folder.


@pytest.fixture
def usage(store, caplog):
    caplog.set_level(logging.INFO, logger="discord_bot.storage")

    async def run(used, limit=1000, warn=80):
        if used:
            await put_picture(store, 1, 1, "a.png", b"x" * used)
        config = Config(limit / GB, warn)
        caplog.clear()
        await storage.report(store, config)
        return caplog.records

    return run


async def test_reports_the_total_without_a_warning_when_there_is_room(usage):
    [record] = await usage(500)
    assert record.levelname == "INFO"
    assert "1 saved picture" in record.getMessage()
    assert "(50%)" in record.getMessage()


async def test_warns_from_the_threshold(usage):
    info, warning = await usage(800)
    assert warning.levelname == "WARNING"
    assert "80% full" in warning.getMessage()
    assert "picture_storage_gb" in warning.getMessage()


async def test_just_under_the_threshold_does_not_warn(usage):
    assert [r.levelname for r in await usage(799)] == ["INFO"]


async def test_says_so_when_full(usage):
    _, warning = await usage(1000)
    assert "is full" in warning.getMessage()


def test_sizes_are_readable():
    assert storage.size(1536 * 1024) == "1.50 MB"
    assert storage.size(GB * 3 // 2) == "1.50 GB"
    assert storage.size(0) == "0.00 MB"
