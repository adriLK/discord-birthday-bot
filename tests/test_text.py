"""Checks lang/en.toml, the file that is meant to be rewritten."""

import ast
import re
from pathlib import Path

import pytest

from scripts import text

ROOT = Path(__file__).resolve().parent.parent
REAL = text.read(text.LANGUAGE_FILE)
FROZEN = text.read(Path(__file__).with_name("wording.toml"))
SOURCES = [ROOT / "bot.py", *(ROOT / "cogs").glob("*.py"), *(ROOT / "scripts").glob("*.py")]
# Keys that are built while running.
BUILT = ("months.", "weekdays.", "pronoun.", "settings.command.", "terminal.pack.bad_")


def placeholders(string):
    return set(re.findall(r"\{(\w+)\}", string))


def test_it_has_the_same_entries_as_the_tests_copy():
    assert sorted(REAL) == sorted(FROZEN)


@pytest.mark.parametrize("key", sorted(REAL))
def test_no_placeholder_the_bot_will_not_fill(key):
    assert placeholders(REAL[key]) <= placeholders(FROZEN.get(key, ""))


@pytest.mark.parametrize("key", sorted(REAL))
def test_within_discords_limits(key):
    if ".command." in key:
        assert 0 < len(REAL[key]) <= 100
    elif key.startswith("modal.") and ".reply." not in key:
        assert 0 < len(REAL[key]) <= (100 if key.endswith(".help") else 45)


def test_every_entry_is_used_and_every_used_key_exists():
    used = set()
    for path in SOURCES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            # Any string that names an entry counts, since some are chosen before the call.
            if isinstance(node, ast.Constant) and node.value in REAL:
                used.add(node.value)
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", None) == "t"
                and isinstance(node.args[0], ast.Constant)
            ):
                assert node.args[0].value in REAL, f"{path.name}: {node.args[0].value}"
    assert {key for key in REAL if not key.startswith(BUILT)} - used == set()


def test_a_word_without_a_value_stays_as_typed():
    assert text.t("modal.messages.help", date="x").count("{user}") == 1
