"""Turn a state into warnings, cautions and advisories, the three levels of an aircraft's alerting system.

A warning needs the owner now, a caution soon, an advisory is good to know. Plain rules, no memory: what was
true before is passed in.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from flight_deck.reading import Reading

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
    raise NotImplementedError
