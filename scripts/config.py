"""Settings read from config.toml."""

import logging
import tomllib
from dataclasses import dataclass
from pathlib import Path

from scripts.text import t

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
    return t(
        "terminal.config.new_file",
        picture_storage_gb=f"{defaults.picture_storage_gb:g}",
        warn_at_percent=defaults.warn_at_percent,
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
        logger.warning(t("terminal.config.not_created", file=path.name, error=error))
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
        message = t("terminal.config.unreadable", file=path.name, error=error.strerror or error)
        raise ConfigError(message) from error
    try:
        values = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(t("terminal.config.invalid", file=path.name, error=error)) from error

    unknown = sorted(set(values) - {"picture_storage_gb", "warn_at_percent"})
    if unknown:
        names = ", ".join(unknown)
        raise ConfigError(t("terminal.config.unknown_setting", file=path.name, names=names))

    config = Config(**values)
    if not _number(config.picture_storage_gb) or not 0 < config.picture_storage_gb < 1e6:
        raise ConfigError(t("terminal.config.bad_storage", file=path.name))
    if (
        not isinstance(config.warn_at_percent, int)
        or isinstance(config.warn_at_percent, bool)
        or not 1 <= config.warn_at_percent <= 100
    ):
        raise ConfigError(t("terminal.config.bad_percent", file=path.name))
    return config
