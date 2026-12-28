import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from flight_deck.queues import RunningTask, parse_journal, read_queues
from flight_deck.reading import SourceError

INDIA = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 28, 14, 30, tzinfo=UTC)  # 20:00 in India
TASKS = [
    {"id": "A1", "title": "Read the feed"},
    {"id": "A2", "title": "Rank the items"},
    {"id": "A3", "title": "Send"},
]


def event(time, kind, task=None, **more):
    return {"t": f"2026-12-28 {time}", "ev": kind, **({"task": task} if task else {}), **more}


def write_queue(folder, name, *events, tasks=TASKS, stopped=False, config=None):
    place = folder / name
    place.mkdir()
    (place / "tasks.json").write_text(json.dumps(tasks))
    (place / "journal.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in events))
    if config is not None:
        (place / "config.json").write_text(json.dumps(config))
    if stopped:
        (place / "STOP").touch()


def test_a_journal_with_half_a_line_in_it():
    text = '{"t": "2026-12-28 19:36:56", "ev": "start", "task": "A1"}\n{"t": "2026-12-28 19:3\n\n[]\n{"ev": "ok"}\n'
    assert [entry["ev"] for entry in parse_journal(text)] == ["start"]


def test_a_running_queue(tmp_path):
    write_queue(
        tmp_path,
        "news",
        event("19:00:00", "start", "A1", n=1),
        event("19:10:00", "ok", "A1", n=1),
        event("19:50:00", "start", "A2", n=2),
    )
    [queue] = read_queues(tmp_path, NOW, INDIA)
    assert (queue.name, queue.done, queue.total, queue.stopped, queue.problem) == ("news", 1, 3, False, None)
    assert queue.running == RunningTask("A2", "Rank the items", 2, datetime(2026, 12, 28, 14, 20, tzinfo=UTC))
    assert queue.last_event_at == datetime(2026, 12, 28, 14, 20, tzinfo=UTC)


def test_a_start_left_behind_by_a_power_cut_is_not_running(tmp_path):
    write_queue(tmp_path, "news", event("09:00:00", "start", "A1", n=1))
    [queue] = read_queues(tmp_path, NOW, INDIA)
    assert queue.running is None
    assert queue.last_event_at == datetime(2026, 12, 28, 3, 30, tzinfo=UTC)


def test_three_failures_block_a_task(tmp_path):
    failures = [event(f"19:0{n}:00", "fail", "A2", n=n, why="a check failed") for n in (1, 2, 3)]
    write_queue(tmp_path, "news", event("19:00:00", "fail", "A1", n=1), *failures, stopped=True)
    [queue] = read_queues(tmp_path, NOW, INDIA)
    assert (queue.blocked, queue.stopped, queue.running) == (("A2",), True, None)


def test_a_stop_event_can_name_finished_tasks(tmp_path):
    write_queue(
        tmp_path,
        "news",
        event("19:00:00", "stop", why="queue finished", done=["OLD1", "A1", "A2"], left=["A3"]),
    )
    [queue] = read_queues(tmp_path, NOW, INDIA)
    assert (queue.done, queue.total) == (2, 3)


def test_running_queues_come_first_then_the_most_recent(tmp_path):
    write_queue(tmp_path, "empty")
    write_queue(tmp_path, "older", event("10:00:00", "ok", "A1"))
    write_queue(tmp_path, "newer", event("19:59:00", "ok", "A1"))
    write_queue(tmp_path, "running", event("19:30:00", "start", "A1", n=1))
    (tmp_path / "notes").mkdir()
    assert [queue.name for queue in read_queues(tmp_path, NOW, INDIA)] == [
        "running",
        "newer",
        "older",
        "empty",
    ]


def test_a_broken_queue_does_not_hide_the_others(tmp_path):
    write_queue(tmp_path, "good")
    write_queue(tmp_path, "bad", event("19:00:00", "ok", "A1"))
    (tmp_path / "bad" / "tasks.json").write_text('[{"id": "A1"')
    bad, good = read_queues(tmp_path, NOW, INDIA)
    assert (good.name, good.total, good.problem) == ("good", 3, None)
    assert (bad.name, bad.done, bad.total) == ("bad", 0, 0)
    assert "tasks.json" in bad.problem


def test_a_folder_that_is_not_there(tmp_path):
    with pytest.raises(SourceError, match="none"):
        read_queues(tmp_path / "none", NOW, INDIA)
