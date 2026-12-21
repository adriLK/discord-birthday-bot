import pytest

from scripts import messages
from scripts.store import Server


def render(text, name="Ann", server="Club", date="December 20"):
    return messages.render(text, mention="<@1>", name=name, server=server, date=date)


def test_the_default_messages():
    assert render(messages.template(Server(1), False)) == "Today, December 20, is Ann's birthday! 🎂"
    assert render(messages.template(Server(1), True)) == "December 20 was Ann's birthday! 🎂"


def test_custom_text_follows_the_default_in_a_new_paragraph():
    on_day = messages.template(Server(1, message="Cake in {server}!"), False)
    assert on_day == messages.DEFAULT_MESSAGE + "\n\nCake in {server}!"
    late = messages.template(Server(1, belated_message="Sorry!"), True)
    assert late == messages.DEFAULT_BELATED + "\n\nSorry!"


def test_custom_text_never_replaces_the_default():
    for belated in (False, True):
        text = messages.template(Server(1, message="A", belated_message="B"), belated)
        assert text.startswith(messages.DEFAULT_BELATED if belated else messages.DEFAULT_MESSAGE)


def test_custom_messages_are_independent():
    assert messages.template(Server(1, message="A"), True) == messages.DEFAULT_BELATED
    assert messages.template(Server(1, belated_message="B"), False) == messages.DEFAULT_MESSAGE


def test_rendered_custom_text():
    server = Server(1, message="Join us in {server}.\nCake for {name}!")
    assert render(messages.template(server, False)) == (
        "Today, December 20, is Ann's birthday! 🎂\n\nJoin us in Club.\nCake for Ann!"
    )


def test_every_placeholder():
    assert render("{user}|{name}|{server}|{date}|{user}") == "<@1>|Ann|Club|December 20|<@1>"


@pytest.mark.parametrize("text", ["{Date}", "{DATE}", "{date}", "{dAtE}"])
def test_placeholders_ignore_capitalization(text):
    assert render(text) == "December 20"


def test_other_placeholders_ignore_capitalization_too():
    assert render("{USER} {Name} {SERVER}") == "<@1> Ann Club"
    assert messages.pings("Hi {User}")


def test_values_are_not_expanded_again():
    assert render("{name} {server}", name="{server}", server="{user}") == "{server} {user}"


@pytest.mark.parametrize("text", ["{user.__class__}", "{0}", "{", "{}", "{name!r}", "{dates}"])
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


@pytest.mark.parametrize("text", ["", "   ", "\r\n", " \n "])
def test_blank_text_means_nothing_is_added(text):
    assert messages.normalize(text) is None


def test_normalize():
    assert messages.normalize(" a\r\nb ") == "a\nb"


@pytest.mark.parametrize(
    "placeholder,value",
    [
        ("{user}", "<@" + "9" * 20 + ">"),
        ("{name}", "_" * 32),
        ("{server}", "<" * 100),
        ("{date}", "September 30"),
    ],
)
def test_longest_result_is_never_exceeded(placeholder, value):
    actual = value if placeholder in ("{user}", "{date}") else messages.plain(value)
    assert len(actual) <= messages.longest_result(placeholder)


def test_every_real_date_fits_in_the_longest_result():
    from scripts import dates

    longest = max(len(dates.format_day(m, d)) for m in range(1, 13) for d in (28, 29, 30))
    assert longest <= messages.longest_result("{date}")


def test_render_never_exceeds_discords_limit():
    assert len(render("{server}" * 100, server="_" * 100)) == messages.POST_LIMIT


def test_unknown_placeholders():
    assert messages.unknown_placeholders("{user} {users} {age} {name} {age} {Date}") == [
        "{age}",
        "{users}",
    ]


def test_pings():
    assert messages.pings("Hi {user}")
    assert not messages.pings("Hi {name}")
    assert not messages.pings(messages.DEFAULT_MESSAGE)  # The default doesn't ping.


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
