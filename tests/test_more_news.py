import json
from datetime import date

import pytest

from flight_deck.news import parse_items, read_news
from flight_deck.reading import SourceError


def only(entry):
    [item] = parse_items({"items": [entry]})
    return item


@pytest.mark.parametrize(
    "entry",
    [
        "javascript:alert('https://a.example')",
        " https://a.example/",
        "https://",
        "http:///path",
        "https:a.example",
        "//a.example/x",
        "ftp://a.example/",
        "http://[broken",
        "data:text/html,x",
        {"title": "no address"},
        ["https://a.example/"],
        None,
    ],
)
def test_entries_that_are_left_out(entry):
    items = parse_items({"items": [entry, "http://kept.example/"]})
    assert [item.url for item in items] == ["http://kept.example/"]


def test_capitals_in_the_scheme_are_fine_and_the_address_is_unchanged():
    item = only("HTTPS://User@News.Example:444/A?b=C#d")
    assert (item.url, item.source) == ("HTTPS://User@News.Example:444/A?b=C#d", "news.example")


@pytest.mark.parametrize("value", [None, "", "  \n", 5, ["x"]])
def test_replacements_for_title_source_and_summary(value):
    item = only({"url": "http://a.example/1", "title": value, "source": value, "summary": value})
    assert (item.title, item.source) == ("http://a.example/1", "a.example")
    assert item.summary == (value if isinstance(value, str) else "")


@pytest.mark.parametrize(
    ("score", "kept"),
    [(0, 0), (-2.5, -2.5), (True, None), ("9", None), (float("nan"), None), (float("inf"), None)],
)
def test_scores(score, kept):
    assert only({"url": "http://a.example/", "score": score}).score == kept


def test_text_from_outside_is_passed_on_unchanged_and_in_order():
    entries = [{"url": "http://b.example/", "title": "<b>बड़ा</b> & co"}, "http://a.example/"]
    assert [item.title for item in parse_items({"items": entries})] == [
        "<b>बड़ा</b> & co",
        "http://a.example/",
    ]


@pytest.mark.parametrize(
    "meta", [None, [], "items", {}, {"items": None}, {"items": {"url": "http://a.example"}}]
)
def test_meta_of_another_shape(meta):
    with pytest.raises(SourceError):
        parse_items(meta)


def test_a_day_without_items_is_a_briefing(tmp_path):
    (tmp_path / "2027-01-01").mkdir()
    (tmp_path / "2027-01-01" / "meta.json").write_text('{"items": []}')
    news = read_news(tmp_path, date(2027, 1, 1))
    assert (news.date, news.items) == (date(2027, 1, 1), ())


def test_the_day_before_the_first_of_a_year_and_never_tomorrow(tmp_path):
    for day in ("2026-12-31", "2027-01-02"):
        (tmp_path / day).mkdir()
        (tmp_path / day / "meta.json").write_text(json.dumps({"date": "1999-01-01", "items": []}))
    assert read_news(tmp_path, date(2027, 1, 1)).date == date(2026, 12, 31)


@pytest.mark.parametrize("content", [b"{", b"\xff", b'{"items": 3}'])
def test_a_broken_newest_day_is_reported_and_not_replaced_by_the_day_before(tmp_path, content):
    for day in ("2026-12-30", "2026-12-31"):
        (tmp_path / day).mkdir()
        (tmp_path / day / "meta.json").write_bytes(b'{"items": []}')
    (tmp_path / "2026-12-31" / "meta.json").write_bytes(content)
    with pytest.raises(SourceError) as caught:
        read_news(tmp_path, date(2026, 12, 31))
    assert "meta.json" in str(caught.value)


def test_no_outbox_at_all(tmp_path):
    with pytest.raises(SourceError, match="^no briefing for 2026-03-01 or the day before$"):
        read_news(tmp_path / "none", date(2026, 3, 1))
