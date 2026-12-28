"""Ask every source at the same time, and never let one failure or one slow source hide the others."""

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from flight_deck.reading import Reading

TIME_LIMIT_SECONDS = 1.5
FRESH_SECONDS = 1.0

type Source = Callable[[datetime], object]
"""source(now): measures and returns a value, or raises SourceError with the reason."""

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class State:
    """Everything the panel shows, at one moment. `readings` has one entry per section, and "alerts" last."""

    now: datetime
    version: str
    readings: Mapping[str, Reading[Any]]

    def as_json(self) -> dict[str, Any]:
        """{"now", "version", and one key per section}, made of values that json.dumps accepts."""
        raise NotImplementedError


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
        raise NotImplementedError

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
        raise NotImplementedError
