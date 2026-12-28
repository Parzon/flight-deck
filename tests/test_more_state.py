import subprocess
import sys
import threading
import time
from datetime import UTC, date, datetime, timedelta

from flight_deck.gpu import Gpu, Holder
from flight_deck.reading import SourceError
from flight_deck.state import StateReader

START = datetime(2027, 1, 1, 6, 0, tzinfo=UTC)


class Time:
    """A clock and a stopwatch that move only when told to."""

    def __init__(self):
        self.seconds = 0.0

    def clock(self):
        return START + timedelta(seconds=self.seconds)

    def stopwatch(self):
        return self.seconds


def make(sources, times=None, mode="code", limit=5.0):
    times = times or Time()
    return StateReader(
        sources,
        version="v",
        mode=lambda: mode,
        clock=times.clock,
        stopwatch=times.stopwatch,
        time_limit_seconds=limit,
    )


def test_all_sources_run_at_the_same_time():
    together = threading.Barrier(8, timeout=4)

    def source(now):
        together.wait()  # passes only when all eight are here
        return now

    state = make({str(number): source for number in range(8)}).read()
    assert [reading.ok for reading in state.readings.values()] == [True] * 9
    assert {state.readings[str(number)].value for number in range(8)} == {START}


def test_several_slow_sources_share_one_limit():
    release = threading.Event()
    sources = {f"slow{number}": lambda now: release.wait(20) for number in range(6)}
    began = time.monotonic()
    state = make({**sources, "quick": lambda now: 1}, limit=0.2).read()
    took = time.monotonic() - began
    release.set()
    assert took < 1.0
    assert [reading.ok for reading in state.readings.values()] == [False] * 6 + [True, True]
    assert state.readings["slow5"].why == "no answer within 0.2 s"


def test_ten_threads_share_one_measurement():
    calls, found, start = [], [], threading.Barrier(10)

    def source(now):
        calls.append(now)
        time.sleep(0.05)
        return 1

    states = make({"claude": source})

    def ask():
        start.wait()
        found.append(states.read())

    threads = [threading.Thread(target=ask) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(calls) == 1
    assert len({id(state) for state in found}) == 1


def test_the_age_of_a_state_counts_from_its_end():
    times = Time()

    def source(now):
        times.seconds += 3  # the measurement itself takes three seconds
        return 1

    states = make({"claude": source}, times)
    first = states.read()
    times.seconds += 0.5
    assert states.read() is first


def test_a_late_result_is_never_shown():
    times, first_may_end, calls = Time(), threading.Event(), []

    def source(now):
        calls.append(now)
        if len(calls) == 1:
            first_may_end.wait(20)
            return "late"
        return "fresh"

    states = make({"claude": source}, times, limit=0.6)
    assert not states.read().readings["claude"].ok
    times.seconds += 5
    threading.Timer(0.05, first_may_end.set).start()
    second = states.read().readings["claude"]  # the first call ends while this one waits
    assert (second.ok, second.why, second.at) == (
        False,
        "was still busy with an earlier reading",
        START + timedelta(seconds=5),
    )
    assert len(calls) == 1
    times.seconds += 5
    third = states.read().readings["claude"]
    assert (third.ok, third.value) == (True, "fresh")


def test_a_source_that_failed_is_asked_again():
    times, answers = Time(), iter([SourceError("not yet"), KeyError("oops"), 7])

    def source(now):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    states, seen = make({"claude": source}, times), []
    for _ in range(3):
        reading = states.read().readings["claude"]
        seen.append((reading.ok, reading.value, reading.why))
        times.seconds += 2
    assert seen == [(False, None, "not yet"), (False, None, "KeyError: 'oops'"), (True, 7, None)]


def test_an_expected_failure_is_not_logged_as_a_mistake(caplog):
    def source(now):
        raise SourceError("off")

    make({"claude": source}).read()
    assert "Traceback" not in caplog.text


def test_the_mode_reaches_the_alerts():
    def model(now):
        raise SourceError("off")

    assert make({"model": model}, mode="media").read().readings["alerts"].value == ()
    [alert] = make({"model": model}).read().readings["alerts"].value
    assert alert.code == "model-down"


def test_values_become_plain_json():
    gpu = Gpu("Card", 1, 2, None, 3, 4.5, None, "code", (Holder("a", 1),))
    state = make(
        {"gpu": lambda now: gpu, "news": lambda now: {"date": date(2027, 1, 1)}, "claude": lambda now: None}
    ).read()
    plain = state.as_json()
    assert plain["gpu"]["value"]["holders"] == [{"name": "a", "memory_mib": 1}]
    assert plain["news"]["value"] == {"date": "2027-01-01"}
    assert plain["claude"] == {"ok": True, "at": "2027-01-01T06:00:00Z", "value": None}
    assert list(plain) == ["now", "version", "gpu", "news", "claude", "alerts"]


def test_no_sources():
    assert list(make({}).read().readings) == ["alerts"]


def test_a_source_that_never_ends_does_not_keep_the_program_alive():
    program = """
import time
from flight_deck.state import StateReader
reader = StateReader({"x": lambda now: time.sleep(60)}, version="v", mode=lambda: "code", time_limit_seconds=0.1)
print(reader.read().readings["x"].why)
"""
    done = subprocess.run(
        [sys.executable, "-c", program], capture_output=True, text=True, timeout=10, env={"PYTHONPATH": "src"}
    )
    assert done.stdout.strip() == "no answer within 0.1 s"
