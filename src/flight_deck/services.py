"""State of each listed systemd user unit, and switching one on or off.

Only units in the switchboard can be named, and always as one argument of an argument list, never through a
shell. "On" is `enable --now` and "off" is `disable --now`, so a switch keeps its position across a reboot.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from flight_deck.config import Switch
from flight_deck.outside import Run

READ_TIMEOUT_SECONDS = 1.0
SWITCH_TIMEOUT_SECONDS = 30.0
SHOW_COMMAND: Sequence[str] = (
    "systemctl",
    "--user",
    "show",
    "--timestamp=unix",
    "--property=Id,LoadState,ActiveState,SubState,Result,StateChangeTimestamp",
    "--",
)
"""Followed by the units. The answers come in the same order, separated by an empty line."""

TIMERS_COMMAND: Sequence[str] = ("systemctl", "--user", "list-timers", "--all", "--output=json", "--")
"""Followed by the timer units. `show` gives the next run only as local text, this gives microseconds."""


class UnknownService(LookupError):  # noqa: N818 (an answer to a request, not a fault of the program)
    """The id is not in the switchboard."""


class NotConfirmed(Exception):  # noqa: N818
    """A guarded service was to be switched off without the second confirmation."""


class SwitchRefused(Exception):  # noqa: N818
    """systemd did not do it. str() is its message."""


@dataclass(frozen=True)
class ServiceState:
    """One switch of the panel. `state` is "on", "off", "starting" or "failed".

    `since` is when the state last changed, `next_run_at` when a timer fires next (None for a service). `note` adds
    what the four words cannot say, and is None when there is nothing to add.
    """

    id: str
    title: str
    purpose: str
    group: str
    state: str
    guarded: bool
    since: datetime | None
    next_run_at: datetime | None
    note: str | None


def parse_show(text: str) -> list[dict[str, str]]:
    """Split the answer of SHOW_COMMAND into one {property: value} per unit, in the order of the answer.

    Units are separated by one or more empty lines. A line is split at its first "=" only. systemd chooses the
    order of the lines within a unit, and it differs between a service and a timer.
    """
    raise NotImplementedError


def describe(switch: Switch, unit: Mapping[str, str], next_run_at: datetime | None) -> ServiceState:
    """Put a switch and what systemd says about its unit together. The first line that fits decides:

      LoadState is "not-found"                  off       note "not installed"
      SubState is "auto-restart"                failed    note "keeps restarting"
      ActiveState is "failed"                   failed    note "ended with: " and Result
      ActiveState is "activating"               starting
      ActiveState is "active", "reloading" or
        "deactivating" (it still holds what it
        holds until it has ended)               on
      anything else                             off

    systemd calls a unit that crashes and restarts for ever "activating": without the second line it would look
    like a slow start. `since` comes from StateChangeTimestamp, "@1798481882" in seconds since 1970, and is None
    when that is empty or absent.
    """
    raise NotImplementedError


def read_services(switches: Sequence[Switch], run: Run) -> tuple[ServiceState, ...]:
    """The state of every switch, in the order of `switches`.

    Runs one command for all units: SHOW_COMMAND followed by the units. If any unit ends in ".timer", also
    TIMERS_COMMAND followed by those units; its answer is a JSON list of objects such as
    {"next": 1798493400000000, "unit": "backup.timer"}, `next` in microseconds since 1970. `next` can be null or 0,
    and a timer that is not installed is absent from the list: `next_run_at` is then None. Both commands get
    READ_TIMEOUT_SECONDS. Without switches no command is run at all, because `show` without a unit describes the
    whole session.

    Raises ValueError, before running anything, for a unit that does not match UNIT_NAME in full. Raises
    SourceError when a command ends with a code other than 0 ("systemctl failed: " and its message), when the
    number of answers is not the number of units, or when the timer list is not JSON of that shape.
    """
    raise NotImplementedError


def switch_service(
    switches: Sequence[Switch], service_id: str, *, on: bool, confirmed: bool, run: Run
) -> ServiceState:
    """Switch one unit on or off and return its state afterwards.

    Runs exactly ("systemctl", "--user", "enable" or "disable", "--now", "--", unit) with SWITCH_TIMEOUT_SECONDS and
    then reads the state of that one unit as `read_services` does. Switching to the position it already has does the
    same and is harmless.

    Raises, without running anything:
      UnknownService  no switch has this id. A unit name is not an id
      NotConfirmed    the switch is guarded, `on` is false and `confirmed` is false. Switching on never needs it
      ValueError      the unit does not match UNIT_NAME in full
    Raises SwitchRefused when the command ends with a code other than 0, with what it wrote to `err` without white
    space around it, or "systemctl ended with code N" when it wrote nothing; and when `run` raises SourceError, with
    that message. A SourceError from reading the state afterwards is passed on.
    """
    raise NotImplementedError
