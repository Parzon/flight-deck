"""Ask every source at the same time, and never let one failure or one slow source hide the others."""

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from flight_deck.alerts import Alert, find_alerts
from flight_deck.reading import Reading, SourceError, missing, taken, to_json

TIME_LIMIT_SECONDS = 1.5
FRESH_SECONDS = 1.0

type Source = Callable[[datetime], object]
"""source(now): measures and returns a value, or raises SourceError with the reason."""

log = logging.getLogger(__name__)


@dataclass
class _SourceRun:
    """One source thread, started for `started_for`, and what it put in `holder` when it finished."""

    thread: threading.Thread
    started_for: datetime
    holder: dict[str, Any]


def _collect_source_result(source: Source, now: datetime, holder: dict[str, Any]) -> None:
    """Call `source(now)` and store its value, or its error, in `holder`."""
    try:
        holder["value"] = source(now)
    except SourceError as error:
        holder["error"] = error
    except Exception as error:
        log.exception("a source raised an unexpected error")
        holder["error"] = error


@dataclass(frozen=True)
class State:
    """Everything the panel shows, at one moment. `readings` has one entry per section, and "alerts" last."""

    now: datetime
    version: str
    readings: Mapping[str, Reading[Any]]

    def as_json(self) -> dict[str, Any]:
        """{"now", "version", and one key per section}, made of values that json.dumps accepts."""
        result: dict[str, Any] = {"now": to_json(self.now), "version": self.version}
        for name, reading in self.readings.items():
            result[name] = to_json(reading)
        return result


class StateReader:
    """Gives the current state to any number of threads, and measures at most once per FRESH_SECONDS.

    `sources` maps a section's name to its source. `mode` returns "code" or "media". `clock` returns the time in UTC;
    `stopwatch` returns seconds that never go backwards and serves only to tell how old the last state is. The time
    limit is always real time.
    """

    def __init__(
        self,
        sources: Mapping[str, Source],
        *,
        version: str,
        mode: Callable[[], str],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        stopwatch: Callable[[], float] = time.monotonic,
        time_limit_seconds: float = TIME_LIMIT_SECONDS,
    ) -> None:
        self._sources: dict[str, Source] = dict(sources)
        self._version = version
        self._mode = mode
        self._clock = clock
        self._stopwatch = stopwatch
        self._time_limit_seconds = time_limit_seconds
        self._lock = threading.Lock()
        self._cached_state: State | None = None
        self._cached_finished_stopwatch: float | None = None
        self._previous_alerts: tuple[Alert, ...] = ()
        self._pending: dict[str, _SourceRun] = {}

    def read(self) -> State:
        """The state, at most FRESH_SECONDS old by `stopwatch`.

        When the last state was finished less than FRESH_SECONDS ago, that same object is returned and no source is
        asked. Otherwise one thread measures and all others that call meanwhile wait and get its result, so ten open
        tabs cost as much as one.

        Measuring: every source is called with the same `now` from `clock`, each in a thread of its own, all at the
        same time. The sections keep the order of `sources`, and every reading has `at` = `now`.
          - It returns a value: a reading that is ok.
          - It raises SourceError: not ok, `why` is the error's text.
          - It raises anything else: not ok, `why` is "TypeError: " and its text, for example. This is a mistake in the
            program, so it is also logged with its traceback. It never reaches the caller.
          - It has not finished `time_limit_seconds` after the start, a limit that all sources share: not ok, `why` is
            "no answer within 1.5 s". It cannot be stopped, so it runs on; its late result is thrown away.
          - It is still running from an earlier call: it is NOT started a second time, because sources remember things
            between calls. It gets the rest of the time limit to finish, and otherwise is not ok with the same `why`.
            Even if it finishes in time, that result was measured for an earlier moment: `why` is then "was still busy
            with an earlier reading".

        The section "alerts" is added last: an ok reading with `find_alerts` of the other sections, where `previous` is
        the alerts of the state before.

        The threads must not keep the program alive when it ends.
        """
        with self._lock:
            if (
                self._cached_state is not None
                and self._cached_finished_stopwatch is not None
                and self._stopwatch() - self._cached_finished_stopwatch < FRESH_SECONDS
            ):
                return self._cached_state
            state = self._measure()
            self._cached_state = state
            self._cached_finished_stopwatch = self._stopwatch()
            return state

    def _measure(self) -> State:
        """Measure every source once, add the alerts, and return the new state."""
        now = self._clock()
        deadline = time.monotonic() + self._time_limit_seconds
        runs, reused = self._start_runs(now)
        readings = self._collect_readings(now, deadline, runs, reused)
        alerts = find_alerts(readings, mode=self._mode(), previous=self._previous_alerts, now=now)
        readings["alerts"] = taken(alerts, at=now)
        self._previous_alerts = alerts
        return State(now=now, version=self._version, readings=readings)

    def _start_runs(self, now: datetime) -> tuple[dict[str, _SourceRun], set[str]]:
        """Start a thread per source, reusing one that is still running, and return the runs in source order."""
        runs: dict[str, _SourceRun] = {}
        reused: set[str] = set()
        for name, source in self._sources.items():
            pending = self._pending.get(name)
            if pending is not None and pending.thread.is_alive():
                runs[name] = pending
                reused.add(name)
                continue
            if pending is not None:
                del self._pending[name]
            holder: dict[str, Any] = {}
            thread = threading.Thread(target=_collect_source_result, args=(source, now, holder), daemon=True)
            run = _SourceRun(thread=thread, started_for=now, holder=holder)
            self._pending[name] = run
            runs[name] = run
        for name, run in runs.items():
            if name not in reused:
                run.thread.start()
        return runs, reused

    def _collect_readings(
        self,
        now: datetime,
        deadline: float,
        runs: dict[str, _SourceRun],
        reused: set[str],
    ) -> dict[str, Reading[Any]]:
        """Wait for every run until the shared `deadline`, then turn each run into a reading."""
        for run in runs.values():
            run.thread.join(timeout=max(0.0, deadline - time.monotonic()))
        timeout_why = f"no answer within {self._time_limit_seconds:g} s"
        return {name: self._reading_for(name, run, now, reused, timeout_why) for name, run in runs.items()}

    def _reading_for(
        self,
        name: str,
        run: _SourceRun,
        now: datetime,
        reused: set[str],
        timeout_why: str,
    ) -> Reading[Any]:
        """The reading for one run: a timeout, a stale reused result, an error, or the value."""
        if run.thread.is_alive():
            return missing(timeout_why, at=now)
        if self._pending.get(name) is run:
            del self._pending[name]
        if name in reused:
            return missing("was still busy with an earlier reading", at=now)
        if "error" in run.holder:
            error = run.holder["error"]
            if isinstance(error, SourceError):
                return missing(str(error), at=now)
            return missing(f"{type(error).__name__}: {error}", at=now)
        return taken(run.holder.get("value"), at=now)
