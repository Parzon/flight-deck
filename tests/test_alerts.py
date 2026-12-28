from datetime import UTC, datetime, timedelta

import pytest

from flight_deck.alerts import Alert, find_alerts
from flight_deck.gpu import Gpu
from flight_deck.host import Host
from flight_deck.queues import QueueProgress
from flight_deck.reading import missing, taken
from flight_deck.services import ServiceState

NOW = datetime(2026, 12, 29, 0, 30, tzinfo=UTC)


def gpu(used=1000, total=10000, temperature=60):
    return taken(Gpu("Card", used, total, 50, temperature, 200.0, 300.0, "code", ()), NOW)


def host(disk_free=600.0):
    return taken(Host(1000, 0.5, 24, 9000, 64000, disk_free, 900.0), NOW)


def service(state, note=None):
    return ServiceState("model", "Language model", "Answers.", "Model", state, False, None, None, note)


def queue(name, done, total, stopped):
    return QueueProgress(name, done, total, stopped, None, (), None)


def alerts(mode="code", previous=(), **readings):
    return find_alerts(readings, mode=mode, previous=previous, now=NOW)


def short(found):
    return [(alert.level, alert.code, alert.text) for alert in found]


def test_a_healthy_machine_has_no_alerts():
    services = taken((service("on"), service("starting"), service("off")), NOW)
    assert alerts(gpu=gpu(), host=host(), model=taken(object(), NOW), services=services) == ()


@pytest.mark.parametrize(
    ("degrees", "level"), [(83, None), (84, "caution"), (89, "caution"), (90, "warning")]
)
def test_gpu_temperature(degrees, level):
    expected = [(level, "gpu-temperature", f"The GPU is at {degrees} °C")] if level else []
    assert short(alerts(gpu=gpu(temperature=degrees))) == expected


def test_gpu_memory():
    assert short(alerts(gpu=gpu(used=9500))) == []
    assert short(alerts(gpu=gpu(used=9720))) == [("caution", "gpu-memory", "GPU memory is 97% full")]


@pytest.mark.parametrize(
    ("free", "level"), [(50.0, None), (49.9, "caution"), (15.0, "caution"), (14.9, "warning")]
)
def test_disk(free, level):
    expected = [(level, "disk-low", f"Only {free} GiB of disk left")] if level else []
    assert short(alerts(host=host(disk_free=free))) == expected


def test_a_failed_service_and_a_stopped_queue():
    services = taken((service("failed", "keeps restarting"),), NOW)
    queues = taken((queue("news", 6, 9, True), queue("ended", 9, 9, True), queue("busy", 1, 9, False)), NOW)
    assert short(alerts(services=services, queues=queues)) == [
        ("warning", "service-failed:model", "Language model has failed: keeps restarting"),
        ("caution", "queue-stopped:news", "Queue news is stopped with 6 of 9 tasks done"),
    ]


def test_the_model_may_be_off_only_in_media_mode():
    model = missing("connection refused", NOW)
    assert short(alerts(model=model)) == [
        ("warning", "model-down", "The model server is down: connection refused")
    ]
    assert alerts(model=model, mode="media") == ()


def test_a_source_without_a_reading_is_an_advisory():
    found = alerts(news=missing("no briefing", NOW), gpu=missing("nvidia-smi timed out after 1 s", NOW))
    assert short(found) == [
        ("advisory", "source:gpu", "No reading for gpu: nvidia-smi timed out after 1 s"),
        ("advisory", "source:news", "No reading for news: no briefing"),
    ]


def test_since_is_kept_while_the_condition_lasts():
    began = NOW - timedelta(minutes=20)
    previous = [Alert("caution", "gpu-temperature", "The GPU is at 85 °C", began)]
    [alert] = alerts(gpu=gpu(temperature=91), previous=previous)
    assert alert == Alert("warning", "gpu-temperature", "The GPU is at 91 °C", began)
    [alert] = alerts(gpu=gpu(used=9900), previous=previous)
    assert (alert.code, alert.since) == ("gpu-memory", NOW)
