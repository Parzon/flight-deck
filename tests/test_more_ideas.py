import hashlib
import json
import os
import threading
from datetime import UTC, datetime, timedelta, timezone

import pytest

from flight_deck.ideas import IdeaBox, IdeaError, parse_idea
from flight_deck.reading import SourceError

AT = datetime(2027, 1, 1, 3, 4, 5, 999999, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def file(header, text="t"):
    return f"---\n{header}\n---\n\n{text}".encode()


def test_the_name_uses_utc_and_the_hash_of_the_text(tmp_path):
    text = "../../etc/passwd; $(rm -rf /) é"
    idea = IdeaBox(tmp_path).save(text, AT)
    digest = hashlib.sha256(text.encode()).hexdigest()[:8]
    assert idea.id == f"20261231-213405-{digest}"
    assert [path.name for path in tmp_path.iterdir()] == [f"{idea.id}.md"]
    assert idea.at == datetime(2026, 12, 31, 21, 34, 5, tzinfo=UTC)
    assert parse_idea((tmp_path / f"{idea.id}.md").read_bytes()) == idea


@pytest.mark.parametrize(
    "text", ["\r\n", "a\rb", "\n\n\nx\n\n\n", "---", "a\n---\nb", "x\u2028y\x0cz", "status: done", "\ufeffx"]
)
def test_texts_that_are_easy_to_damage(tmp_path, text):
    box = IdeaBox(tmp_path)
    if not text.strip():
        with pytest.raises(IdeaError):
            box.save(text, AT)
        return
    saved = box.save(text, AT)
    assert box.all() == (saved,)
    assert saved.text == text


def test_the_longest_text(tmp_path):
    text = "💡" * 4000
    assert IdeaBox(tmp_path).save(text, AT).text == text
    with pytest.raises(IdeaError):
        IdeaBox(tmp_path).save(text + " ", AT)


def test_half_a_surrogate_pair_from_json(tmp_path):
    with pytest.raises(IdeaError):
        IdeaBox(tmp_path / "new").save(json.loads('"\\ud800 idea"'), AT)
    assert not (tmp_path / "new").exists() or list((tmp_path / "new").iterdir()) == []


@pytest.mark.parametrize(("seconds", "files"), [(0, 1), (60, 1), (-60, 1), (61, 2), (-61, 2)])
def test_the_limits_of_the_same_idea(tmp_path, seconds, files):
    at = AT.replace(microsecond=0)
    IdeaBox(tmp_path).save("x", at)
    IdeaBox(tmp_path).save("x", at + timedelta(seconds=seconds))
    assert len(list(tmp_path.iterdir())) == files


def test_a_repeat_returns_the_idea_as_it_is_now(tmp_path):
    box = IdeaBox(tmp_path)
    first = box.save("x", AT)
    path = tmp_path / f"{first.id}.md"
    path.write_bytes(path.read_bytes().replace(b"status: open", b"status: done"))
    again = box.save("x", AT + timedelta(seconds=5))
    assert (again.id, again.status) == (first.id, "done")


def test_many_threads_saving_the_same_text(tmp_path):
    box, start, found = IdeaBox(tmp_path), threading.Barrier(8), []

    def click(number):
        start.wait()
        found.append(box.save("same", AT + timedelta(seconds=number)))

    threads = [threading.Thread(target=click, args=(number,)) for number in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len({idea.id for idea in found}) == 1
    assert len(list(tmp_path.iterdir())) == 1


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("status: Done", "done"),
        ("status:rejected", "rejected"),
        ("status: opne", "open"),
        ("status:", "open"),
        ("other: 1", "open"),
        ("  status :  TAKEN  ", "taken"),
    ],
)
def test_how_a_status_is_understood(status, expected):
    assert parse_idea(file(f"id: a\n{status}\ncreated: 2027-01-01T00:00:00Z")).status == expected


def test_a_header_edited_by_hand():
    idea = parse_idea(
        file("created: 2027-01-01T05:30:00+05:30\nnote: see https://a.example/x: y\nid: my-idea", "\n text")
    )
    assert (idea.id, idea.at, idea.text) == ("my-idea", datetime(2027, 1, 1, tzinfo=UTC), "\n text")
    assert (
        parse_idea(b"---\nid: a\ncreated: 2027-01-01T00:00:00Z\n---\nno empty line").text == "no empty line"
    )
    assert parse_idea(b"---\nid: a\ncreated: 2027-01-01T00:00:00Z\n---\n").text == ""


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"---",
        b"text\n---\nid: a\ncreated: 2027-01-01T00:00:00Z\n---\n\nt",
        file("id: a"),
        file("id: a\ncreated: soon"),
        file("id: a\ncreated: 2027-01-01T00:00:00"),
        file("id:\ncreated: 2027-01-01T00:00:00Z"),
        file("created: 2027-01-01T00:00:00Z"),
        b"---\nid: a\ncreated: 2027-01-01T00:00:00Z\n\ntext without a closing line",
    ],
)
def test_files_that_are_not_ideas(content):
    assert parse_idea(content) is None


def test_the_order_and_what_the_summary_holds(tmp_path):
    for name, created, status in (
        ("b", 1, "done"),
        ("a", 1, "open"),
        ("c", 3, "taken"),
        ("d", 2, "open"),
        ("e", 0, "open"),
        ("f", 0, "open"),
    ):
        (tmp_path / f"{name}.md").write_bytes(
            file(f"id: {name}\nstatus: {status}\ncreated: 2027-01-01T00:0{created}:00Z")
        )
    box = IdeaBox(tmp_path)
    assert [idea.id for idea in box.all()] == ["c", "d", "a", "b", "e", "f"]
    summary = box.summary()
    assert (summary.open, [idea.id for idea in summary.latest]) == (4, ["c", "d", "a", "b", "e"])


def test_a_power_cut_before_the_rename_leaves_no_idea(tmp_path, monkeypatch):
    class PowerCut(BaseException):
        pass

    def cut(*args, **kwargs):
        raise PowerCut

    box = IdeaBox(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", cut)
        patch.setattr(os, "rename", cut)
        with pytest.raises(PowerCut):
            box.save("x", AT)
    assert IdeaBox(tmp_path).all() == ()
    assert list(tmp_path.glob("*.md")) == []
    saved = IdeaBox(tmp_path).save("x", AT)
    assert IdeaBox(tmp_path).all() == (saved,)


def test_a_failed_rename_removes_the_temporary_file(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "replace", fail)
    monkeypatch.setattr(os, "rename", fail)
    with pytest.raises(PermissionError):
        IdeaBox(tmp_path).save("x", AT)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_an_idea_that_cannot_be_read(tmp_path):
    (tmp_path / "locked.md").write_bytes(file("id: a\ncreated: 2027-01-01T00:00:00Z"))
    (tmp_path / "locked.md").chmod(0)
    with pytest.raises(SourceError):
        IdeaBox(tmp_path).all()
