import threading
import time
from datetime import UTC, date, datetime

import pytest

from flight_deck.history import METRICS, History
from flight_deck.host import Host
from flight_deck.model_server import DayTotals, ModelServer
from flight_deck.reading import missing, taken
from flight_deck.sampler import INTERVAL_SECONDS, numbers_of, run_sampler, take_sample
from flight_deck.state import State

AT = datetime(2027, 5, 1, tzinfo=UTC)
MODEL = ModelServer("m", None, (), 0, 1, 0, 0.0, None, 5, 6)
HOST = Host(1, 0.0, 2, 3, 4, 5.0, 6.0)


def test_zero_is_kept_as_a_number():
    numbers = numbers_of(
        State(AT, "v", {"model": taken(MODEL, AT), "host": taken(HOST, AT), "gpu": missing("off", AT)})
    )
    assert numbers == {**dict.fromkeys(METRICS), "model.output_tokens_per_second": 0.0, "host.load_1m": 0.0}


def test_a_state_without_any_section():
    assert numbers_of(State(AT, "v", {})) == dict.fromkeys(METRICS)


def test_the_totals_are_asked_after_the_state_was_read(tmp_path):
    order = []
    history = History(tmp_path / "h")

    def read_state():
        order.append("state")
        return State(AT, "v", {"host": taken(HOST, AT)})

    def totals():
        order.append("totals")
        return DayTotals(date(2027, 5, 1), len(order), 0, 0, 0)

    take_sample(read_state, history, totals)
    take_sample(read_state, history, totals)
    assert order == ["state", "totals"] * 2
    assert history.load_totals().output_tokens == 4
    assert history.points("host.load_1m", 1, AT)[-1] == (AT, 0.0)
    history.close()


class Stop(threading.Event):
    def __init__(self, rounds):
        super().__init__()
        self.waits, self.rounds = [], rounds

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if len(self.waits) == self.rounds:
            self.set()
        return self.is_set()


def test_a_sample_longer_than_the_interval_is_followed_at_once_and_nothing_is_made_up_for():
    seconds = iter([0.0, 35.0, 35.0, 36.0, 45.0, 45.0])
    stop, calls = Stop(99), []

    def sample():
        calls.append(1)
        if len(calls) == 3:
            stop.set()

    run_sampler(sample, stop, interval_seconds=10.0, stopwatch=lambda: next(seconds))
    assert len(calls) == 3
    assert min(stop.waits) >= 0
    assert next(wait for wait in stop.waits if wait > 0) == 9.0  # none after the long sample


def test_a_failed_sample_also_waits_for_the_rest_only():
    seconds = iter([0.0, 4.0])
    stop = Stop(1)

    def sample():
        raise OSError(5, "Input/output error")

    run_sampler(sample, stop, stopwatch=lambda: next(seconds))
    assert stop.waits == [INTERVAL_SECONDS - 4.0]


@pytest.mark.parametrize("error", [ValueError("x"), KeyError("x"), AttributeError("x")])
def test_other_errors_are_passed_on(error):
    def sample():
        raise error

    with pytest.raises(type(error)):
        run_sampler(sample, Stop(3))


def test_stopping_ends_a_long_wait_immediately():
    stop, sampled = threading.Event(), threading.Event()
    thread = threading.Thread(target=run_sampler, args=(sampled.set, stop), kwargs={"interval_seconds": 60.0})
    thread.start()
    assert sampled.wait(5)
    began = time.monotonic()
    stop.set()
    thread.join(5)
    assert not thread.is_alive()
    assert time.monotonic() - began < 2
