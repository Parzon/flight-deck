import json
import threading
from datetime import UTC, datetime

from flight_deck.reading import SourceError
from flight_deck.state import StateReader

NOW = datetime(2026, 12, 29, 0, 30, tzinfo=UTC)


class Stopwatch:
    seconds = 100.0

    def __call__(self):
        return self.seconds


def broken(now):
    raise SourceError("the sensor is off")


def reader(sources, **options):
    settings = {
        "version": "1.2.3",
        "mode": lambda: "code",
        "clock": lambda: NOW,
        "stopwatch": Stopwatch(),
        **options,
    }
    return StateReader(sources, **settings)


def test_every_source_becomes_a_section_in_the_given_order():
    state = reader({"ideas": lambda now: {"open": 2}, "claude": lambda now: 5}).read()
    assert list(state.readings) == ["ideas", "claude", "alerts"]
    assert state.as_json() == {
        "now": "2026-12-29T00:30:00Z",
        "version": "1.2.3",
        "ideas": {"ok": True, "at": "2026-12-29T00:30:00Z", "value": {"open": 2}},
        "claude": {"ok": True, "at": "2026-12-29T00:30:00Z", "value": 5},
        "alerts": {"ok": True, "at": "2026-12-29T00:30:00Z", "value": []},
    }


def test_a_failing_source_gives_its_reason_and_an_alert():
    state = reader({"news": broken, "claude": lambda now: 5}).read()
    assert (state.readings["news"].ok, state.readings["news"].why) == (False, "the sensor is off")
    assert state.readings["claude"].value == 5
    assert [alert.code for alert in state.readings["alerts"].value] == ["source:news"]
    json.dumps(state.as_json())


def test_a_mistake_in_a_source_is_logged_and_does_not_reach_the_caller(caplog):
    state = reader({"news": lambda now: 1 / 0}).read()
    assert state.readings["news"].why == "ZeroDivisionError: division by zero"
    assert "Traceback" in caplog.text


def test_a_slow_source_does_not_delay_the_others():
    release = threading.Event()
    sources = {"news": lambda now: release.wait(20), "claude": lambda now: 5}
    state = reader(sources, time_limit_seconds=0.1).read()
    release.set()
    assert (state.readings["news"].ok, state.readings["news"].why) == (False, "no answer within 0.1 s")
    assert state.readings["claude"].ok


def test_a_state_is_used_again_for_one_second():
    calls, stopwatch = [], Stopwatch()
    states = reader({"claude": calls.append}, stopwatch=stopwatch)
    first = states.read()
    stopwatch.seconds += 0.9
    assert states.read() is first
    assert calls == [NOW]
    stopwatch.seconds += 0.1
    assert states.read() is not first
    assert calls == [NOW, NOW]


def test_a_source_that_is_still_busy_is_not_started_twice():
    release, calls, stopwatch = threading.Event(), [], Stopwatch()

    def slow(now):
        calls.append(now)
        release.wait(20)

    states = reader({"claude": slow}, stopwatch=stopwatch, time_limit_seconds=0.05)
    for _ in range(3):
        assert not states.read().readings["claude"].ok
        stopwatch.seconds += 2
    release.set()
    assert calls == [NOW]


def test_alerts_remember_when_they_began():
    times = iter([NOW, NOW.replace(minute=31)])
    stopwatch = Stopwatch()
    states = reader({"news": broken}, clock=lambda: next(times), stopwatch=stopwatch)
    states.read()
    stopwatch.seconds += 5
    [alert] = states.read().readings["alerts"].value
    assert alert.since == NOW
