import pytest

from birthdays import messages
from birthdays.store import Server


def render(text, name="Ann", server="Club"):
    return messages.render(text, mention="<@1>", name=name, server=server)


def test_defaults_are_the_original_wording():
    assert render(messages.template(Server(1), False)) == "🎂 Happy birthday, <@1>!"
    assert render(messages.template(Server(1), True)) == "🎂 Happy belated birthday, <@1>!"


def test_custom_messages_are_independent():
    assert messages.template(Server(1, message="A"), True) == messages.DEFAULT_BELATED
    assert messages.template(Server(1, belated_message="B"), False) == messages.DEFAULT_MESSAGE
    assert messages.template(Server(1, message="A", belated_message="B"), True) == "B"


def test_every_placeholder():
    assert render("{user}|{name}|{server}|{user}") == "<@1>|Ann|Club|<@1>"


def test_values_are_not_expanded_again():
    assert render("{name} {server}", name="{server}", server="{user}") == "{server} {user}"


@pytest.mark.parametrize("text", ["{user.__class__}", "{0}", "{", "{}", "{name!r}", "{USER}"])
def test_other_braces_are_left_as_typed(text):
    assert render(text) == text


@pytest.mark.parametrize(
    "name,expected",
    [
        ("_bob_", "\\_bob\\_"),
        ("[free](https://x.test)", "\\[free](https://x.test)"),
        ("<@999>", "\\<@999>"),
        ("# big", "\\# big"),
    ],
)
def test_names_cannot_inject_formatting(name, expected):
    assert render("{name}", name=name) == expected


def test_admins_own_formatting_is_kept():
    assert render("**Party**\n<#5>") == "**Party**\n<#5>"


@pytest.mark.parametrize(
    "text", ["", "   ", "\r\n", messages.DEFAULT_MESSAGE, " 🎂 Happy birthday, {user}! "]
)
def test_blank_or_default_resets(text):
    assert messages.normalize(text, messages.DEFAULT_MESSAGE) is None


def test_normalize():
    assert messages.normalize(" a\r\nb ", "default") == "a\nb"


@pytest.mark.parametrize(
    "placeholder,value",
    [("{user}", "<@" + "9" * 20 + ">"), ("{name}", "_" * 32), ("{server}", "<" * 100)],
)
def test_longest_result_is_never_exceeded(placeholder, value):
    actual = value if placeholder == "{user}" else messages.plain(value)
    assert len(actual) <= messages.longest_result(placeholder)


def test_render_never_exceeds_discords_limit():
    assert len(render("{server}" * 100, server="_" * 100)) == messages.POST_LIMIT


def test_unknown_placeholders():
    assert messages.unknown_placeholders("{user} {users} {age} {name} {age}") == [
        "{age}",
        "{users}",
    ]


def test_pings():
    assert messages.pings("Hi {user}")
    assert not messages.pings("Hi {name}")


@pytest.mark.parametrize(
    "text,value", [("#F47FFF", 0xF47FFF), ("00ff00", 0x00FF00), (" #000000 ", 0)]
)
def test_color(text, value):
    assert messages.parse_color(text) == value


@pytest.mark.parametrize(
    "text", ["", "red", "#fff", "#1234567", "#GGGGGG", "0x123456", "-12345"]
)
def test_bad_color(text):
    assert messages.parse_color(text) is None
