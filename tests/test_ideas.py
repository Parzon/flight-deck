import os
from datetime import UTC, datetime, timedelta

import pytest

from flight_deck.ideas import Idea, IdeaBox, IdeaError, parse_idea

NOW = datetime(2026, 12, 29, 0, 30, 0, 250000, tzinfo=UTC)


def test_an_idea_becomes_one_readable_file(tmp_path):
    idea = IdeaBox(tmp_path / "ideas").save("hello", NOW)
    assert idea == Idea("20261229-003000-2cf24dba", "hello", NOW.replace(microsecond=0), "open")
    [path] = (tmp_path / "ideas").iterdir()
    assert path.name == "20261229-003000-2cf24dba.md"
    assert path.read_bytes() == (
        b"---\nid: 20261229-003000-2cf24dba\nstatus: open\ncreated: 2026-12-29T00:30:00Z\n---\n\nhello"
    )


@pytest.mark.parametrize(
    "text", ["  two lines\r\nwith spaces \n\n", "---\nid: x\n---\n\ntext", "\nघर की रोशनी 💡"]
)
def test_the_text_comes_back_exactly(tmp_path, text):
    box = IdeaBox(tmp_path)
    box.save(text, NOW)
    assert [idea.text for idea in box.all()] == [text]


@pytest.mark.parametrize("text", ["", "  \n\t", "x" * 4001, "half a pair \ud83d"])
def test_text_that_cannot_be_an_idea(tmp_path, text):
    with pytest.raises(IdeaError):
        IdeaBox(tmp_path).save(text, NOW)
    assert list(tmp_path.iterdir()) == []


def test_a_double_click_makes_one_idea(tmp_path):
    first = IdeaBox(tmp_path).save("lamp", NOW)
    assert IdeaBox(tmp_path).save("lamp", NOW + timedelta(seconds=59)) == first
    IdeaBox(tmp_path).save("Lamp", NOW + timedelta(seconds=59))
    IdeaBox(tmp_path).save("lamp", NOW + timedelta(seconds=61))
    assert len(list(tmp_path.iterdir())) == 3


def test_a_status_changed_by_hand_is_seen(tmp_path):
    box = IdeaBox(tmp_path)
    box.save("lamp", NOW)
    [path] = tmp_path.iterdir()
    path.write_text(path.read_text().replace("status: open", "status: taken\nby: claude"))
    [idea] = box.all()
    assert (idea.status, idea.text) == ("taken", "lamp")


def test_files_that_are_not_ideas_are_left_out(tmp_path):
    (tmp_path / "README.md").write_text("# Ideas\n")
    (tmp_path / "half.md").write_text("---\nid: a\nstatus: open\n")
    assert IdeaBox(tmp_path).all() == ()
    assert parse_idea(b"\xff\xfe") is None


def test_the_summary_counts_open_ideas_and_shows_the_newest(tmp_path):
    box = IdeaBox(tmp_path)
    for minute in range(7):
        box.save(f"idea {minute}", NOW + timedelta(minutes=minute))
    summary = box.summary()
    assert summary.open == 7
    assert [idea.text for idea in summary.latest] == ["idea 6", "idea 5", "idea 4", "idea 3", "idea 2"]


def test_a_failure_while_writing_leaves_nothing_behind(tmp_path, monkeypatch):
    def fail(*_):
        raise OSError(28, "No space left on device")

    box = IdeaBox(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", fail)
        with pytest.raises(OSError, match="No space left"):
            box.save("lamp", NOW)
    assert list(tmp_path.iterdir()) == []
    assert box.save("lamp", NOW).text == "lamp"


def test_a_folder_that_is_not_there_yet(tmp_path):
    summary = IdeaBox(tmp_path / "none").summary()
    assert (summary.open, summary.latest) == (0, ())
