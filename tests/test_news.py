import json
from datetime import date

import pytest

from flight_deck.news import NewsItem, parse_items, read_news
from flight_deck.reading import SourceError

TODAY = date(2026, 12, 29)
ITEM = {
    "title": "Tiny Tutors",
    "url": "https://arxiv.example/abs/1",
    "source": "arxiv",
    "summary": "A small tutor.",
    "score": 21.5,
}


def write_day(outbox, name, *items):
    (outbox / name).mkdir(parents=True)
    (outbox / name / "meta.json").write_text(json.dumps({"date": name, "items": items}), encoding="utf-8")


def test_a_complete_item():
    assert parse_items({"items": [ITEM]}) == (
        NewsItem("Tiny Tutors", "https://arxiv.example/abs/1", "arxiv", "A small tutor.", 21.5),
    )


def test_an_item_that_is_only_an_address():
    [item] = parse_items({"items": ["https://Lab.example:8443/note?id=1"]})
    assert item == NewsItem(
        "https://Lab.example:8443/note?id=1", "https://Lab.example:8443/note?id=1", "lab.example", "", None
    )


@pytest.mark.parametrize("url", ["javascript:alert(1)", "file:///etc/passwd", "", None, 7])
def test_only_web_links_are_kept(url):
    assert parse_items({"items": [{**ITEM, "url": url}]}) == ()


def test_meta_without_a_list_of_items():
    with pytest.raises(SourceError):
        parse_items({"date": "2026-12-29"})


def test_todays_briefing_is_used(tmp_path):
    write_day(tmp_path, "2026-12-28", "https://old.example/")
    write_day(tmp_path, "2026-12-29", ITEM)
    news = read_news(tmp_path, TODAY)
    assert news.date == TODAY
    assert [item.title for item in news.items] == ["Tiny Tutors"]


def test_yesterdays_is_used_until_todays_is_finished(tmp_path):
    write_day(tmp_path, "2026-12-28", ITEM)
    write_day(tmp_path, "2026-12-29.tmp", ITEM)
    (tmp_path / "2026-12-29").mkdir()
    assert read_news(tmp_path, TODAY).date == date(2026, 12, 28)


def test_an_older_briefing_is_never_shown(tmp_path):
    write_day(tmp_path, "2026-12-27", ITEM)
    with pytest.raises(SourceError) as caught:
        read_news(tmp_path, TODAY)
    assert str(caught.value) == "no briefing for 2026-12-29 or the day before"
