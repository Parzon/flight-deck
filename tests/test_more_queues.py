import json
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from flight_deck.queues import parse_journal, progress, read_queues

PARIS = ZoneInfo("Europe/Paris")
NOW = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)  # 14:00 in Paris
TASKS = [{"id": "T1", "title": "One"}, {"id": "T2"}, {"id": "T3", "title": ""}]


def event(time, kind, task=None, **more):
    return {"t": time, "ev": kind, "task": task, **more}


def look(*events, settings=None, tasks=TASKS, stopped=False, now=NOW):
    return progress("q", tasks, events, settings or {}, stopped=stopped, now=now, time_zone=PARIS)


def test_journal_lines_that_are_ignored():
    good = '{"t": "2026-07-01 01:02:03", "ev": "ok", "task": "T1", "why": "ünïcode"}'
    bad = [
        '{"t": "2026-07-01 01:0{"t": "2026-07-01 01:02:03", "ev": "ok"}',
        '{"t": "2026-07-01T01:02:03Z", "ev": "ok"}',
        '{"t": "2026-02-31 01:02:03", "ev": "ok"}',
        '{"t": 5, "ev": "ok"}',
        '{"t": "2026-07-01 01:02:03", "ev": 1}',
        "null",
        "5",
        '"text"',
        "\x00\x00",
    ]
    assert parse_journal("\n".join([good, *bad, good])) == [json.loads(good)] * 2
    assert parse_journal("") == []


def test_tasks_from_an_earlier_list_do_not_count():
    queue = look(
        event("2026-06-30 10:00:00", "ok", "OLD"), event("2026-06-30 10:00:01", "stop", done=["OLD", "T1"])
    )
    assert (queue.done, queue.total) == (1, 3)


def test_a_task_done_twice_counts_once():
    queue = look(
        event("2026-06-30 10:00:00", "ok", "T1"),
        event("2026-06-30 10:00:01", "stop", done=["T1"]),
        event("2026-06-30 10:00:02", "ok", "T1"),
    )
    assert queue.done == 1


def test_a_task_that_passed_after_failures_is_not_blocked():
    failures = [event("2026-07-01 10:00:00", "fail", "T1")] * 3
    assert look(*failures).blocked == ("T1",)
    queue = look(*failures, event("2026-07-01 11:00:00", "ok", "T1"))
    assert (queue.blocked, queue.done) == ((), 1)


def test_the_queue_can_allow_more_attempts_and_blocked_keeps_the_order_of_the_tasks():
    failures = [event("2026-07-01 10:00:00", "fail", task) for task in ("T3", "T1", "T1", "T3", "OLD", "OLD")]
    assert look(*failures, settings={"max_attempts": 2}).blocked == ("T1", "T3")
    assert look(*failures).blocked == ()


@pytest.mark.parametrize(
    ("settings", "minutes", "runs"),
    [
        ({}, 70, True),
        ({}, 71, False),
        ({"timeout": 6000}, 130, True),
        ({"timeout": 6000}, 131, False),
        ({"timeout": 60}, 32, False),
    ],
)
def test_how_long_a_start_means_running(settings, minutes, runs):
    began = NOW.astimezone(PARIS) - timedelta(minutes=minutes)
    queue = look(event(began.strftime("%Y-%m-%d %H:%M:%S"), "start", "T1", n=3), settings=settings)
    assert (queue.running is not None) is runs


def test_local_summer_time_and_replacements_for_title_and_attempt():
    running = look(event("2026-07-01 13:59:00", "start", "T2")).running
    assert (running.task, running.title, running.attempt) == ("T2", "T2", 1)
    assert running.since == datetime(2026, 7, 1, 11, 59, tzinfo=UTC)
    assert running.since.utcoffset() == timedelta(0)
    assert look(event("2026-07-01 13:59:00", "start", "T3", n=2)).running.title == "T3"


@pytest.mark.parametrize(
    "last",
    [
        event("2026-07-01 13:59:30", "ok", "T1"),
        event("2026-07-01 13:59:30", "fail", "T1"),
        event("2026-07-01 13:59:30", "stop", done=[]),
        event("2026-07-01 13:59:30", "start", "OLD"),
    ],
)
def test_nothing_runs_when_the_last_event_is_something_else(last):
    assert look(event("2026-07-01 13:59:00", "start", "T1", n=1), last).running is None


def test_no_events_and_no_tasks():
    queue = look(tasks=[], stopped=True)
    assert (queue.done, queue.total, queue.last_event_at, queue.running, queue.blocked, queue.stopped) == (
        0,
        0,
        None,
        None,
        (),
        True,
    )


def write_queue(folder, name, tasks="[]", **files):
    (folder / name).mkdir()
    (folder / name / "tasks.json").write_text(tasks)
    for file, content in files.items():
        (
            folder / name / {"journal": "journal.jsonl", "config": "config.json", "stop": "STOP"}[file]
        ).write_text(content)


def test_a_new_queue_has_neither_journal_nor_config(tmp_path):
    write_queue(tmp_path, "fresh", '[{"id": "T1"}]')
    (tmp_path / "file.txt").write_text("not a queue")
    [queue] = read_queues(tmp_path, NOW, PARIS)
    assert (queue.name, queue.total, queue.problem, queue.stopped) == ("fresh", 1, None, False)


@pytest.mark.parametrize(
    ("tasks", "config", "named"),
    [
        ("{}", "{}", "tasks.json"),
        ('[{"title": "no id"}]', "{}", "tasks.json"),
        ("[1]", "{}", "tasks.json"),
        ("[]", "[]", "config.json"),
        ("[]", "{", "config.json"),
        ("", "{}", "tasks.json"),
    ],
)
def test_files_that_cannot_be_used(tmp_path, tasks, config, named):
    write_queue(
        tmp_path,
        "bad",
        tasks,
        config=config,
        stop="why",
        journal='{"t": "2026-07-01 13:59:00", "ev": "start", "task": "T1"}\n',
    )
    [queue] = read_queues(tmp_path, NOW, PARIS)
    assert named in queue.problem
    assert (queue.done, queue.total, queue.running, queue.blocked, queue.stopped) == (0, 0, None, (), True)


def test_the_order_uses_names_for_equal_times_and_settings_come_from_the_file(tmp_path):
    line = '{"t": "2026-07-01 12:00:00", "ev": "start", "task": "T1", "n": 1}\n'
    for name in ("c", "a", "b"):
        write_queue(tmp_path, name, '[{"id": "T1"}]', journal=line)
    write_queue(tmp_path, "z", '[{"id": "T1"}]', journal=line, config='{"timeout": 9000}')
    assert [(queue.name, queue.running is not None) for queue in read_queues(tmp_path, NOW, PARIS)] == [
        ("z", True),
        ("a", False),
        ("b", False),
        ("c", False),
    ]


def test_an_empty_folder(tmp_path):
    assert read_queues(tmp_path, NOW, PARIS) == ()
