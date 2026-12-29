import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from flight_deck.talks import MOST_CHARACTERS, TalkBox, TalkError, UnknownTalkError, title_of

NOW = datetime(2026, 12, 29, 4, 0, tzinfo=UTC)


@pytest.fixture
def box(tmp_path):
    times = (NOW + timedelta(seconds=n) for n in range(1000))
    return TalkBox(tmp_path / "talks", clock=lambda: next(times))


def test_a_talk_is_on_disk_when_start_returns(box, tmp_path):
    talk = box.start("  a lamp\nthat listens ")
    again = TalkBox(tmp_path / "talks").get(talk.id)
    assert again == talk
    assert (talk.title, talk.state, talk.messages[0].text) == ("a lamp", "thinking", "a lamp\nthat listens")
    assert (tmp_path / "talks").stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("text", ["", " \n ", "x" * (MOST_CHARACTERS + 1), "half \ud83d"])
def test_a_bad_text_makes_no_talk(box, tmp_path, text):
    with pytest.raises(TalkError):
        box.start(text)
    assert box.all() == []


@pytest.mark.parametrize(
    "talk_id", ["", "x", "../../etc/passwd", "20261229-040000-0123456", "20261229-040000-01234567"]
)
def test_an_unknown_id(box, talk_id):
    with pytest.raises(UnknownTalkError):
        box.get(talk_id)


def test_the_last_changed_comes_first_and_a_change_that_fails_changes_nothing(box):
    first, second = box.start("one"), box.start("two")
    assert [talk.id for talk in box.all()] == [second.id, first.id]
    box.change(first.id, lambda talk: replace(talk, state="ready"))
    assert [talk.id for talk in box.all()] == [first.id, second.id]
    with pytest.raises(ZeroDivisionError):
        box.change(first.id, lambda talk: 1 / 0)
    assert box.get(first.id).state == "ready"


def test_damaged_files_do_not_hide_the_others(box, tmp_path):
    good = box.start("one")
    folder = tmp_path / "talks"
    whole = json.loads((folder / f"{good.id}.json").read_text())
    for number, content in enumerate(
        [
            b"",
            b"[]",
            b"\xff",
            json.dumps({**whole, "state": "odd"}).encode(),
            json.dumps({**whole, "more": 1}).encode(),
            json.dumps(whole).encode(),
        ]
    ):
        (folder / f"20261229-040000-0000000{number}.json").write_bytes(content)
    (folder / "notes.json").write_text("{}")
    assert [talk.id for talk in box.all()] == [good.id]


def test_a_long_title_ends_at_a_word():
    assert title_of("word " * 40).endswith("word…") and len(title_of("word " * 40)) <= 70
    assert title_of("  two   spaces \n more") == "two spaces"
