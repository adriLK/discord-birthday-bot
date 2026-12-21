"""Settings read from config.toml."""

import logging
import tomllib
from dataclasses import dataclass
from pathlib import Path

GB = 1024**3

logger = logging.getLogger("discord_bot.config")


class ConfigError(Exception):
    """The file can't be used. The message says why, in words for the person running the bot."""


@dataclass(frozen=True)
class Config:
    picture_storage_gb: float = 1.0
    warn_at_percent: int = 80

    @property
    def picture_limit(self) -> int:
        """Bytes."""
        return int(self.picture_storage_gb * GB)

    @property
    def picture_warning(self) -> int:
        """Bytes at which to start warning."""
        return self.picture_limit * self.warn_at_percent // 100


def default_file() -> str:
    """The text of a new config.toml. It is written from the defaults, so the two can't differ."""
    defaults = Config()
    return (
        "# Settings for the bot. Restart the bot after changing this file.\n"
        "# This file was made with the defaults. If you delete it, a new one is made.\n"
        "\n"
        "# The most space, in GB, that members' birthday pictures may use in total\n"
        "# (1 GB is 1024 MB). When it's full, new pictures are refused until others are removed.\n"
        f"picture_storage_gb = {defaults.picture_storage_gb:g}\n"
        "\n"
        "# Warn in the terminal once pictures use this percent of that space.\n"
        f"warn_at_percent = {defaults.warn_at_percent}\n"
    )


def create_if_missing(path: Path) -> bool:
    """
    Write a config.toml with the defaults if there isn't one. True if it did.
    A folder that can't be written to isn't a reason to stop: the defaults still apply.
    """
    try:
        with path.open("x", encoding="utf-8") as file:  # "x" never overwrites.
            file.write(default_file())
    except FileExistsError:
        return False
    except OSError as error:
        logger.warning("Couldn't create %s, so the defaults are used: %s", path.name, error)
        return False
    return True


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def load(path: Path) -> Config:
    """The settings in the file. A missing file means the defaults."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Config()
    except OSError as error:
        raise ConfigError(f"Couldn't read {path.name}: {error.strerror or error}") from error
    try:
        values = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{path.name} isn't valid: {error}") from error

    unknown = sorted(set(values) - {"picture_storage_gb", "warn_at_percent"})
    if unknown:
        raise ConfigError(f"{path.name} has a setting I don't know: {', '.join(unknown)}")

    config = Config(**values)
    if not _number(config.picture_storage_gb) or not 0 < config.picture_storage_gb < 1e6:
        raise ConfigError(f"picture_storage_gb in {path.name} must be a number above 0.")
    if (
        not isinstance(config.warn_at_percent, int)
        or isinstance(config.warn_at_percent, bool)
        or not 1 <= config.warn_at_percent <= 100
    ):
        raise ConfigError(f"warn_at_percent in {path.name} must be a whole number, 1 to 100.")
    return config
