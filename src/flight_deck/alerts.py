"""Turn a state into warnings, cautions and advisories, the three levels of an aircraft's alerting system.

A warning needs the owner now, a caution soon, an advisory is good to know. Plain rules, no memory: what was
true before is passed in.
"""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from flight_deck.gpu import Gpu
from flight_deck.host import Host
from flight_deck.queues import QueueProgress
from flight_deck.reading import Reading
from flight_deck.services import ServiceState

LEVELS = ("warning", "caution", "advisory")
"""Worst first."""

MEMORY_CAUTION_PERCENT = 95
TEMPERATURE_CAUTION_C = 84
TEMPERATURE_WARNING_C = 90
DISK_CAUTION_GIB = 50
DISK_WARNING_GIB = 15


@dataclass(frozen=True)
class Alert:
    """One line of the alert list. `code` names the condition; `since` is when it was first seen."""

    level: str
    code: str
    text: str
    since: datetime


def find_alerts(
    readings: Mapping[str, Reading[Any]], *, mode: str, previous: Sequence[Alert], now: datetime
) -> tuple[Alert, ...]:
    """Every condition that holds in `readings`, worst level first, then oldest `since` first, then by code.

    `readings` are the sections of the state by name; the values are the dataclasses of the modules (Gpu, Host, a
    tuple of ServiceState, a tuple of QueueProgress). A section that is absent gives no alert. `mode` is "code" or
    "media".

      code               level    when, and text
      gpu-memory         caution  used memory is more than MEMORY_CAUTION_PERCENT of the total
                                  "GPU memory is 97% full" (nearest whole percent)
      gpu-temperature    warning  at or above TEMPERATURE_WARNING_C, else caution at or above TEMPERATURE_CAUTION_C
                                  "The GPU is at 86 °C"
      disk-low           warning  free disk is less than DISK_WARNING_GIB, else caution less than DISK_CAUTION_GIB
                                  "Only 42.5 GiB of disk left"
      service-failed:ID  warning  a service's state is "failed"
                                  "TITLE has failed", and ": NOTE" after it when it has a note
      queue-stopped:NAME caution  a queue is stopped and not all its tasks are done
                                  "Queue NAME is stopped with 6 of 9 tasks done"
      model-down         warning  the section "model" is not ok and `mode` is "code"
                                  "The model server is down: WHY"
      source:SECTION     advisory any other section that is not ok
                                  "No reading for SECTION: WHY"

    In media mode the model is off on purpose, so a "model" that is not ok then gives no alert at all. A temperature
    that is None gives none either.

    `since` is `now` for a new condition. When `previous` has an alert with the same code, its `since` is kept, also
    when the level or the text has changed.
    """
    previous_since_by_code: dict[str, datetime] = {}
    for previous_alert in previous:
        previous_since_by_code.setdefault(previous_alert.code, previous_alert.since)
    drafts: list[tuple[str, str, str]] = []
    for name, reading in readings.items():
        drafts.extend(_alerts_for_section(name, reading, mode))
    alerts = [Alert(level, code, text, previous_since_by_code.get(code, now)) for level, code, text in drafts]
    return tuple(sorted(alerts, key=_alert_order))


def _alert_order(alert: Alert) -> tuple[int, datetime, str]:
    """Sort key: worst level first, then oldest `since`, then code."""
    return (LEVELS.index(alert.level), alert.since, alert.code)


def _alerts_for_section(name: str, reading: Reading[Any], mode: str) -> Iterator[tuple[str, str, str]]:
    """(level, code, text) for one section, without `since`."""
    if not reading.ok:
        yield from _missing_alerts(name, reading.why, mode)
        return
    if reading.value is None:
        return
    if name == "gpu":
        yield from _gpu_alerts(reading.value)
    elif name == "host":
        yield from _host_alerts(reading.value)
    elif name == "services":
        yield from _service_alerts(reading.value)
    elif name == "queues":
        yield from _queue_alerts(reading.value)


def _missing_alerts(name: str, why: str | None, mode: str) -> Iterator[tuple[str, str, str]]:
    """A section without a reading: the model in code mode, otherwise a source advisory."""
    if name == "model":
        if mode == "code":
            yield ("warning", "model-down", f"The model server is down: {why}")
        return
    yield ("advisory", f"source:{name}", f"No reading for {name}: {why}")


def _gpu_alerts(gpu: Gpu) -> Iterator[tuple[str, str, str]]:
    """Memory and temperature are separate: a missing temperature must not hide full memory."""
    if gpu.memory_total_mib > 0 and gpu.memory_used_mib * 100 > MEMORY_CAUTION_PERCENT * gpu.memory_total_mib:
        percent = round(100 * gpu.memory_used_mib / gpu.memory_total_mib)
        yield ("caution", "gpu-memory", f"GPU memory is {percent}% full")
    if gpu.temperature_c is None:
        return
    if gpu.temperature_c >= TEMPERATURE_WARNING_C:
        yield ("warning", "gpu-temperature", f"The GPU is at {gpu.temperature_c} °C")
    elif gpu.temperature_c >= TEMPERATURE_CAUTION_C:
        yield ("caution", "gpu-temperature", f"The GPU is at {gpu.temperature_c} °C")


def _host_alerts(host: Host) -> Iterator[tuple[str, str, str]]:
    """One alert for low disk, at its worst level."""
    if host.disk_free_gib < DISK_WARNING_GIB:
        yield ("warning", "disk-low", f"Only {host.disk_free_gib} GiB of disk left")
    elif host.disk_free_gib < DISK_CAUTION_GIB:
        yield ("caution", "disk-low", f"Only {host.disk_free_gib} GiB of disk left")


def _service_alerts(services: Sequence[ServiceState]) -> Iterator[tuple[str, str, str]]:
    """One warning per failed service."""
    for service in services:
        if service.state != "failed":
            continue
        text = f"{service.title} has failed"
        if service.note:
            text = f"{text}: {service.note}"
        yield ("warning", f"service-failed:{service.id}", text)


def _queue_alerts(queues: Sequence[QueueProgress]) -> Iterator[tuple[str, str, str]]:
    """A stopped queue is only a problem while some of its tasks are still undone."""
    for queue in queues:
        if not queue.stopped or queue.done >= queue.total:
            continue
        yield (
            "caution",
            f"queue-stopped:{queue.name}",
            f"Queue {queue.name} is stopped with {queue.done} of {queue.total} tasks done",
        )
