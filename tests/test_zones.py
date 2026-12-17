import pytest

from birthdays import dates, zones


def test_tzdata_is_installed():
    assert len(zones.NAMES) > 400


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Asia/Tokyo", "Asia/Tokyo"),
        (" asia/tokyo ", "Asia/Tokyo"),
        ("america/los angeles", "America/Los_Angeles"),
        ("utc", "UTC"),
    ],
)
def test_canonical(text, expected):
    assert zones.canonical(text) == expected


@pytest.mark.parametrize(
    "text", ["", "UTC-8", "Mars/Base", "../../etc/passwd", "C:\\x", "Factory"]
)
def test_canonical_rejects(text):
    assert zones.canonical(text) is None


def test_resolve_order():
    assert zones.resolve("Asia/Tokyo", "Europe/Paris").key == "Asia/Tokyo"
    assert zones.resolve(None, "Europe/Paris").key == "Europe/Paris"
    assert zones.resolve(None, None).key == "UTC"


def test_resolve_survives_a_retired_zone():
    assert zones.resolve("Gone/Away", "Europe/Paris").key == "Europe/Paris"
    assert zones.resolve("Gone/Away", "../bad").key == "UTC"


@pytest.mark.parametrize(
    "query,first",
    [
        ("tokyo", "Asia/Tokyo"),
        ("new york", "America/New_York"),
        ("los ang", "America/Los_Angeles"),
        ("utc", "UTC"),
        ("lond", "Europe/London"),
        ("gmt", "Etc/GMT"),
    ],
)
def test_search(query, first):
    assert zones.search(query, 25)[0] == first


def test_search_respects_limit():
    assert len(zones.search("a", 25)) == 25
    assert len(zones.search("", 5)) == 5
    assert zones.search("qqqq", 25) == []


def test_every_label_fits_discords_limit():
    now = dates.utcnow()
    assert all(len(zones.label(name, now)) <= 100 for name in zones.NAMES)
