"""Every 10 s, take a state and store its numbers, so that the graphs grow while no panel is open."""

import logging
import threading
import time
from collections.abc import Callable

from flight_deck.history import History
from flight_deck.model_server import DayTotals
from flight_deck.state import State

INTERVAL_SECONDS = 10.0

log = logging.getLogger(__name__)


def numbers_of(state: State) -> dict[str, float | None]:
    """The value of every name in METRICS: "gpu.power_watts" is the field `power_watts` of the section "gpu".

    None when the section is absent or not ok, or when the field is None. The result always has all of METRICS.
    """
    raise NotImplementedError


def take_sample(
    read_state: Callable[[], State], history: History, totals: Callable[[], DayTotals | None]
) -> None:
    """Read one state and store `numbers_of` it at the state's own `now`. Then save `totals()`, unless it is None.

    `totals` is asked after the state was read, because reading the state is what brings it up to date.
    """
    raise NotImplementedError


def run_sampler(
    sample: Callable[[], None],
    stop: threading.Event,
    *,
    interval_seconds: float = INTERVAL_SECONDS,
    stopwatch: Callable[[], float] = time.monotonic,
) -> None:
    """Call `sample` at once and then every `interval_seconds` until `stop` is set.

    The time between two starts is the interval, whatever a sample takes: a sample of 2 s is followed by a wait of
    8 s. When a sample takes longer than the interval, the next one starts immediately; the ones that were missed
    are not made up for. Waiting ends as soon as `stop` is set. If `stop` is set at the beginning, `sample` is not
    called. `stopwatch` is read when a sample starts and when it has ended, and at no other time.

    A sqlite3.Error or OSError (the disk is full, the file is locked) is logged and the loop goes on: the panel works
    without graphs. Any other exception is a mistake in the program and is passed on.
    """
    raise NotImplementedError
