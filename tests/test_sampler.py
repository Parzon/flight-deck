import sqlite3
import threading
from datetime import UTC, date, datetime

import pytest

from flight_deck.gpu import Gpu
from flight_deck.history import METRICS, History
from flight_deck.model_server import DayTotals
from flight_deck.reading import missing, taken
from flight_deck.sampler import numbers_of, run_sampler, take_sample
from flight_deck.state import State

NOW = datetime(2026, 12, 29, 0, 30, tzinfo=UTC)
GPU = Gpu("Card", 40376, 49140, None, 86, 298.5, 300.0, "code", ())


def state(**readings):
    return State(NOW, "v", readings)


class Stop(threading.Event):
    """Notes how long the loop wants to wait instead of waiting."""

    def __init__(self):
        super().__init__()
        self.waits = []

    def wait(self, timeout=None):
        self.waits.append(timeout)
        return self.is_set()


def test_the_numbers_of_a_state():
    numbers = numbers_of(state(gpu=taken(GPU, NOW), host=missing("no", NOW)))
    assert set(numbers) == set(METRICS)
    assert numbers["gpu.memory_used_mib"] == 40376
    assert numbers["gpu.power_watts"] == 298.5
    assert numbers["gpu.utilization_percent"] is None
    assert numbers["host.load_1m"] is None
    assert numbers["model.output_tokens_per_second"] is None


def test_one_sample_is_stored_with_the_totals(tmp_path):
    history = History(tmp_path / "h.sqlite3")
    totals = DayTotals(date(2026, 12, 29), 1, 2, 3, 4)
    take_sample(lambda: state(gpu=taken(GPU, NOW)), history, lambda: totals)
    assert history.points("gpu.temperature_c", 1, NOW)[-1] == (NOW, 86)
    assert history.load_totals() == totals
    take_sample(lambda: state(), history, lambda: None)
    assert history.load_totals() == totals
    history.close()


def test_the_loop_waits_for_the_rest_of_the_interval():
    stop, seconds, count = Stop(), iter([0.0, 2.0, 10.0, 10.5]), []

    def sample():
        count.append(1)
        if len(count) == 2:
            stop.set()

    run_sampler(sample, stop, interval_seconds=10.0, stopwatch=lambda: next(seconds))
    assert stop.waits[0] == 8.0
    assert len(count) == 2


def test_a_full_disk_does_not_end_the_loop(caplog):
    stop, calls = Stop(), []
    errors = iter([sqlite3.OperationalError("database or disk is full"), OSError(28, "No space"), None])

    def sample():
        calls.append(1)
        error = next(errors)
        if error is None:
            stop.set()
        else:
            raise error

    run_sampler(sample, stop, interval_seconds=1.0)
    assert len(calls) == 3
    assert "disk is full" in caplog.text


def test_a_mistake_in_the_program_ends_the_loop():
    def sample():
        raise TypeError("a mistake")

    with pytest.raises(TypeError):
        run_sampler(sample, Stop())


def test_a_loop_that_is_stopped_before_it_starts():
    stop, calls = Stop(), []
    stop.set()
    run_sampler(lambda: calls.append(1), stop)
    assert calls == []
