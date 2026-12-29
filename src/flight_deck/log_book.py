"""What last happened on this server, asked from the flight recorder, a program of its own."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from flight_deck.outside import Run
from flight_deck.reading import SourceError

MOST_ENTRIES = 40
MOST_TOLD = 8
FRESH_SECONDS = 15.0
TIME_LIMIT_SECONDS = 10.0
STATES = ("running", "ok", "failed", "interrupted")


@dataclass(frozen=True)
class Entry:
    """One piece of work, as the recorder knows it. Times are ISO text."""

    name: str
    title: str
    state: str
    started_at: str
    ended_at: str | None
    summary: str


def _entry(data: dict[str, Any]) -> Entry:
    ended = data["ended_at"]
    if data["state"] not in STATES:
        raise ValueError(data["state"])
    return Entry(
        name=str(data["name"]),
        title=str(data["title"]),
        state=data["state"],
        started_at=str(data["started_at"]),
        ended_at=None if ended is None else str(ended),
        summary=str(data["summary"]),
    )


class LogBook:
    """Asks the recorder at most once per FRESH_SECONDS: each question starts a program."""

    def __init__(self, command: Sequence[str], run: Run) -> None:
        self._command = tuple(command)
        self._run = run
        self._last: tuple[datetime, tuple[Entry, ...]] | None = None

    def read(self, now: datetime) -> tuple[Entry, ...]:
        """The latest work, newest first. Raises SourceError when the recorder does not answer properly."""
        if self._last is not None and 0 <= (now - self._last[0]).total_seconds() < FRESH_SECONDS:
            return self._last[1]
        out = self._ask("last", "--json", "--most", str(MOST_ENTRIES))
        try:
            entries = tuple(_entry(run) for run in json.loads(out)["runs"])
        except (ValueError, KeyError, TypeError) as error:
            raise SourceError("the recorder's answer cannot be read") from error
        self._last = (now, entries)
        return entries

    def tell(self) -> str:
        """The same as text for a model."""
        return self._ask("last", "--most", str(MOST_TOLD)).strip()

    def _ask(self, *arguments: str) -> str:
        done = self._run([*self._command, *arguments], TIME_LIMIT_SECONDS)
        if done.code != 0:
            raise SourceError(
                f"the recorder failed: {(done.err.strip().splitlines() or ['no reason given'])[-1]}"
            )
        return done.out
