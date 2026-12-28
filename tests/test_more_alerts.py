from datetime import UTC, datetime, timedelta

import pytest

from flight_deck.alerts import Alert, find_alerts
from flight_deck.gpu import Gpu
from flight_deck.host import Host
from flight_deck.queues import QueueProgress
from flight_deck.reading import missing, taken
from flight_deck.services import ServiceState

NOW = datetime(2027, 2, 1, 8, 0, tzinfo=UTC)


def ok(value):
    return taken(value, NOW)


def gpu(used, total, temperature=50):
    return ok(Gpu("G", used, total, None, temperature, None, None, "code", ()))


def host(free):
    return ok(Host(1, 0.0, 1, 1, 2, free, 100.0))


def service(id, state, note=None):
    return ServiceState(id, id.title(), "", "", state, True, None, None, note)


def find(readings, mode="code", previous=(), now=NOW):
    return find_alerts(readings, mode=mode, previous=previous, now=now)


def test_no_readings_no_alerts():
    assert find({}) == ()


def test_exactly_95_percent_is_not_more_than_95():
    assert find({"gpu": gpu(46683, 49140)}) == ()
    [alert] = find({"gpu": gpu(46684, 49140)})
    assert (alert.level, alert.text) == ("caution", "GPU memory is 95% full")
    [alert] = find({"gpu": gpu(49140, 49140)})
    assert alert.text == "GPU memory is 100% full"


def test_an_unknown_temperature_gives_no_alert_and_does_not_hide_the_memory():
    assert [alert.code for alert in find({"gpu": gpu(99, 100, None)})] == ["gpu-memory"]


def test_several_conditions_of_one_source():
    assert [(alert.level, alert.code) for alert in find({"gpu": gpu(99, 100, 95)})] == [
        ("warning", "gpu-temperature"),
        ("caution", "gpu-memory"),
    ]


def test_every_failed_service_has_its_own_alert():
    services = ok(
        (
            service("b", "failed"),
            service("a", "failed", "ended with: oom-kill"),
            service("c", "off", "not installed"),
        )
    )
    found = find({"services": services})
    assert [(alert.code, alert.text) for alert in found] == [
        ("service-failed:a", "A has failed: ended with: oom-kill"),
        ("service-failed:b", "B has failed"),
    ]


def test_a_stopped_queue_with_nothing_left_or_nothing_in_it():
    queues = ok(
        tuple(
            QueueProgress(name, done, total, True, None, (), None)
            for name, done, total in (("done", 3, 3), ("empty", 0, 0), ("open", 0, 1))
        )
    )
    assert [alert.code for alert in find({"queues": queues})] == ["queue-stopped:open"]


@pytest.mark.parametrize("name", ["host", "gpu", "claude", "queues", "services", "projects", "ideas"])
def test_every_other_source_in_both_modes(name):
    for mode in ("code", "media"):
        [alert] = find({name: missing("why not", NOW)}, mode=mode)
        assert (alert.level, alert.code, alert.text) == (
            "advisory",
            f"source:{name}",
            f"No reading for {name}: why not",
        )


def test_the_model_gives_one_alert_and_not_two():
    [alert] = find({"model": missing("answered 503", NOW)})
    assert (alert.level, alert.code) == ("warning", "model-down")


def test_the_order_is_level_then_age_then_code():
    old, older = NOW - timedelta(hours=1), NOW - timedelta(hours=2)
    previous = [
        Alert("caution", "disk-low", "", older),
        Alert("advisory", "source:news", "", older),
        Alert("warning", "service-failed:z", "", old),
        Alert("warning", "gone", "", older),
    ]
    readings = {
        "news": missing("x", NOW),
        "host": host(20.0),
        "claude": missing("x", NOW),
        "ideas": missing("x", NOW),
        "gpu": gpu(1, 100, 88),
        "services": ok((service("a", "failed"), service("z", "failed"))),
    }
    found = find(readings, previous=previous)
    assert [(alert.code, alert.since) for alert in found] == [
        ("service-failed:z", old),
        ("service-failed:a", NOW),
        ("disk-low", older),
        ("gpu-temperature", NOW),
        ("source:news", older),
        ("source:claude", NOW),
        ("source:ideas", NOW),
    ]


def test_since_survives_many_rounds_and_starts_again_after_a_pause():
    first = find({"host": host(10.0)})
    second = find({"host": host(40.0)}, previous=first, now=NOW + timedelta(seconds=2))
    assert (second[0].since, second[0].level) == (NOW, "caution")
    third = find({"host": host(60.0)}, previous=second, now=NOW + timedelta(seconds=4))
    assert third == ()
    [fourth] = find({"host": host(10.0)}, previous=third, now=NOW + timedelta(seconds=6))
    assert fourth.since == NOW + timedelta(seconds=6)
