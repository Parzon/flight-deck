"""Progress of each nightshift queue, read from its folder. Nothing here changes a queue.

A queue is a folder with `tasks.json` (the list of tasks), `journal.jsonl` (one line per event, only ever
appended) and, when a person or the runner has stopped it, a file called `STOP`. The journal's times are the
owner's local time without a zone.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from flight_deck.reading import SourceError

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_TIMEOUT_SECONDS = 2400
CHECKS_SECONDS = 1800
"""How long the checks after an attempt may take on top of the attempt's own time limit."""

_TIME_TEXT = re.compile(r"(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})")


@dataclass(frozen=True)
class RunningTask:
    """The task an agent is working on now. `since` is when this attempt started, in UTC."""

    task: str
    title: str
    attempt: int
    since: datetime


@dataclass(frozen=True)
class QueueProgress:
    """One queue. `problem` says why a queue's own files cannot be used; it is None when they can."""

    name: str
    done: int
    total: int
    stopped: bool
    running: RunningTask | None
    blocked: tuple[str, ...]
    last_event_at: datetime | None
    problem: str | None = None


def parse_journal(text: str) -> list[dict[str, Any]]:
    """The events of a journal, oldest first.

        {"t": "2026-12-28 19:36:56", "ev": "start", "task": "D1", "n": 1, "harness": "qwen"}
        {"t": "2026-12-28 19:38:15", "ev": "ok", "task": "D1", "n": 1, "secs": 79}

    A line is kept when it is a JSON object with a text "ev" and a "t" written exactly like the ones above.
    Every other line is ignored: a power cut can leave half a line, in the middle of the file too.
    """
    events: list[dict[str, Any]] = []
    for line in text.splitlines():
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(value, dict):
            continue
        if not isinstance(value.get("ev"), str) or _local_time(value.get("t"), UTC) is None:
            continue
        events.append(value)
    return events


def progress(
    name: str,
    tasks: Sequence[Mapping[str, Any]],
    events: Sequence[Mapping[str, Any]],
    settings: Mapping[str, Any],
    *,
    stopped: bool,
    now: datetime,
    time_zone: ZoneInfo,
) -> QueueProgress:
    """What the files of one queue say. `events` come from `parse_journal`, `settings` from `config.json`.

    Only tasks in `tasks` count. The journal can mention others, from an earlier list with the same journal.
      done     the task has an "ok" event, or is in the "done" list of any "stop" event
      blocked  not done, and at least `settings["max_attempts"]` "fail" events (default DEFAULT_MAX_ATTEMPTS);
               ids in the order of `tasks`
      running  the last event of all is a "start" of a task in `tasks`, and it is not older than
               `settings["timeout"]` seconds (default DEFAULT_TIMEOUT_SECONDS) plus CHECKS_SECONDS. An older one is
               what a power cut leaves behind: nothing is running. `attempt` is the event's "n" (1 if absent),
               `title` the task's title, or its id when that is absent or blank
      last_event_at  the time of the last event of any kind, None without events

    Event times are in `time_zone`; all results are in UTC. `now` is timezone-aware.
    """
    task_ids: list[str] = []
    titles: dict[str, str] = {}
    for task in tasks:
        task_id = _name(task.get("id"))
        if task_id is None:
            continue
        task_ids.append(task_id)
        titles.setdefault(task_id, _title(task, task_id))
    known_ids = set(task_ids)
    done_ids: set[str] = set()
    fail_counts: dict[str, int] = {}
    last_event: Mapping[str, Any] | None = None
    last_event_at: datetime | None = None
    for event in events:
        moment = _valid_event(event, time_zone)
        if moment is None:
            continue
        last_event = event
        last_event_at = moment
        _collect(event, known_ids, done_ids, fail_counts)
    max_attempts = _setting_int(settings, "max_attempts", DEFAULT_MAX_ATTEMPTS, minimum=1)
    blocked = tuple(
        task_id
        for task_id in task_ids
        if task_id not in done_ids and fail_counts.get(task_id, 0) >= max_attempts
    )
    return QueueProgress(
        name=name,
        done=sum(1 for task_id in task_ids if task_id in done_ids),
        total=len(tasks),
        stopped=stopped,
        running=_running(last_event, last_event_at, titles, settings, now),
        blocked=blocked,
        last_event_at=last_event_at,
    )


def read_queues(folder: Path, now: datetime, time_zone: ZoneInfo) -> tuple[QueueProgress, ...]:
    """Every queue in `folder`, in the order the panel shows them.

    A queue is a direct sub-folder that holds `tasks.json`; anything else is ignored. An absent journal means no
    events and an absent `config.json` means no settings. `STOP` stops the queue whatever is in it.

    A queue whose `tasks.json` or `config.json` cannot be used does not hide the others. It is listed with done 0,
    total 0, no running task, nothing blocked, and `problem` set to the name of the file and what is wrong with it;
    `stopped` and `last_event_at` are as usual. `tasks.json` must be a JSON list of objects that each have an "id";
    `config.json` must be a JSON object.

    Order: queues with a running task first; then the newest `last_event_at` first, queues without events last;
    then by name.

    Raises SourceError when `folder` itself cannot be listed.
    """
    try:
        entries = list(folder.iterdir())
    except OSError as error:
        raise SourceError(f"{folder} cannot be listed: {error}") from error
    queues = [
        _read_one_queue(entry, now, time_zone)
        for entry in entries
        if entry.is_dir() and (entry / "tasks.json").exists()
    ]
    queues.sort(key=_order_key)
    return tuple(queues)


def _name(value: object) -> str | None:
    """A non-blank text value, as it is, or None for anything else."""
    return value if isinstance(value, str) and value.strip() else None


def _local_time(value: object, time_zone: tzinfo) -> datetime | None:
    """A journal time written exactly as "2026-12-28 19:36:56", in `time_zone`, or None."""
    if not isinstance(value, str):
        return None
    match = _TIME_TEXT.fullmatch(value)
    if match is None:
        return None
    try:
        return datetime(
            int(match[1]),
            int(match[2]),
            int(match[3]),
            int(match[4]),
            int(match[5]),
            int(match[6]),
            tzinfo=time_zone,
        )
    except ValueError:
        return None


def _valid_event(event: Mapping[str, Any], time_zone: ZoneInfo) -> datetime | None:
    """The event's time in UTC, or None when the event has no usable "ev" or "t"."""
    if not isinstance(event.get("ev"), str):
        return None
    local = _local_time(event.get("t"), time_zone)
    if local is None:
        return None
    return local.astimezone(UTC)


def _title(task: Mapping[str, Any], task_id: str) -> str:
    title = task.get("title")
    return title if isinstance(title, str) and title.strip() else task_id


def _setting_int(settings: Mapping[str, Any], key: str, default: int, *, minimum: int) -> int:
    value = settings.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        return default
    return value


def _attempt(event: Mapping[str, Any]) -> int:
    value = event.get("n", 1)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else 1


def _collect(
    event: Mapping[str, Any],
    known_ids: set[str],
    done_ids: set[str],
    fail_counts: dict[str, int],
) -> None:
    kind = event.get("ev")
    if kind == "ok":
        task_id = _name(event.get("task"))
        if task_id in known_ids:
            done_ids.add(task_id)
    elif kind == "fail":
        task_id = _name(event.get("task"))
        if task_id in known_ids:
            fail_counts[task_id] = fail_counts.get(task_id, 0) + 1
    elif kind == "stop":
        done = event.get("done")
        if isinstance(done, list | tuple):
            for entry in done:
                task_id = _name(entry)
                if task_id in known_ids:
                    done_ids.add(task_id)


def _running(
    last_event: Mapping[str, Any] | None,
    last_event_at: datetime | None,
    titles: dict[str, str],
    settings: Mapping[str, Any],
    now: datetime,
) -> RunningTask | None:
    if last_event is None or last_event_at is None or last_event.get("ev") != "start":
        return None
    task_id = _name(last_event.get("task"))
    if task_id not in titles:
        return None
    timeout_seconds = _setting_int(settings, "timeout", DEFAULT_TIMEOUT_SECONDS, minimum=0)
    if now - last_event_at > timedelta(seconds=timeout_seconds + CHECKS_SECONDS):
        return None
    return RunningTask(
        task=task_id,
        title=titles[task_id],
        attempt=_attempt(last_event),
        since=last_event_at,
    )


def _read_journal(path: Path) -> list[dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return parse_journal(text)


def _last_event_at(events: Sequence[Mapping[str, Any]], time_zone: ZoneInfo) -> datetime | None:
    for event in reversed(events):
        moment = _valid_event(event, time_zone)
        if moment is not None:
            return moment
    return None


def _load_tasks(path: Path) -> list[dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"tasks.json cannot be read: {error}") from error
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"tasks.json is not JSON: {error}") from error
    if not isinstance(data, list):
        raise ValueError('tasks.json must be a JSON list of objects that each have an "id"')
    for index, entry in enumerate(data):
        if not isinstance(entry, dict) or _name(entry.get("id")) is None:
            raise ValueError(f'tasks.json entry {index} must be an object with an "id"')
    return data


def _load_config(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"config.json cannot be read: {error}") from error
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"config.json is not JSON: {error}") from error
    if not isinstance(data, dict):
        raise ValueError("config.json must be a JSON object")
    return data


def _read_one_queue(place: Path, now: datetime, time_zone: ZoneInfo) -> QueueProgress:
    name = place.name
    stopped = (place / "STOP").exists()
    events = _read_journal(place / "journal.jsonl")
    try:
        tasks = _load_tasks(place / "tasks.json")
        settings: Mapping[str, Any] = (
            _load_config(place / "config.json") if (place / "config.json").exists() else {}
        )
    except ValueError as error:
        return QueueProgress(
            name=name,
            done=0,
            total=0,
            stopped=stopped,
            running=None,
            blocked=(),
            last_event_at=_last_event_at(events, time_zone),
            problem=str(error),
        )
    return progress(name, tasks, events, settings, stopped=stopped, now=now, time_zone=time_zone)


def _order_key(queue: QueueProgress) -> tuple[int, int, float, str]:
    return (
        0 if queue.running is not None else 1,
        1 if queue.last_event_at is None else 0,
        -queue.last_event_at.timestamp() if queue.last_event_at is not None else 0.0,
        queue.name,
    )
