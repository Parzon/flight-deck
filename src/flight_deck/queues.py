"""Progress of each nightshift queue, read from its folder. Nothing here changes a queue.

A queue is a folder with `tasks.json` (the list of tasks), `journal.jsonl` (one line per event, only ever
appended) and, when a person or the runner has stopped it, a file called `STOP`. The journal's times are the
owner's local time without a zone.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_TIMEOUT_SECONDS = 2400
CHECKS_SECONDS = 1800
"""How long the checks after an attempt may take on top of the attempt's own time limit."""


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
    raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError
