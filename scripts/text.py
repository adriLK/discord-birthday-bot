"""
Every sentence the bot says comes from lang/en.toml, through t().

The file is read when this module is first imported, because command descriptions
are needed while the cogs are being defined. Restart the bot after editing it.
"""

import re
import tomllib
from pathlib import Path

LANGUAGE_FILE = Path(__file__).resolve().parent.parent / "lang" / "en.toml"
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_strings: dict[str, str] = {}


def read(path: Path) -> dict[str, str]:
    """The strings in a language file, by dotted name such as "birthday.set.saved"."""
    found = {}

    def flatten(table: dict, prefix: str) -> None:
        for key, value in table.items():
            if isinstance(value, dict):
                flatten(value, f"{prefix}{key}.")
            else:
                found[prefix + key] = str(value)

    try:
        flatten(tomllib.loads(path.read_text(encoding="utf-8")), "")
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        # This can't come from the file that failed to load.
        raise SystemExit(f"Couldn't read the language file {path.name}: {error}") from error
    return found


def load(path: Path) -> None:
    strings = read(path)
    _strings.clear()
    _strings.update(strings)


def t(key: str, /, **values: object) -> str:
    """
    A string with its {placeholders} filled in. A {word} that no value was given for
    stays as typed, because some strings show placeholders to the reader.
    """
    return _PLACEHOLDER.sub(
        lambda match: str(values[match[1]]) if match[1] in values else match[0], _strings[key]
    )


load(LANGUAGE_FILE)
