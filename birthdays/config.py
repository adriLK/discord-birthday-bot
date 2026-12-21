"""Settings read from config.toml."""

import tomllib
from dataclasses import dataclass
from pathlib import Path

GB = 1024**3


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
