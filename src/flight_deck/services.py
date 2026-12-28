"""State of each listed systemd user unit, and switching one on or off.

Only units in the switchboard can be named, and always as one argument of an argument list, never through a
shell. "On" is `enable --now` and "off" is `disable --now`, so a switch keeps its position across a reboot.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from flight_deck.config import UNIT_NAME, Switch
from flight_deck.outside import CommandResult, Run
from flight_deck.reading import SourceError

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
    units: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            if current:
                units.append(current)
                current = {}
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        current[key] = value
    if current:
        units.append(current)
    return units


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
    if unit.get("LoadState") == "not-found":
        state, note = "off", "not installed"
    elif unit.get("SubState") == "auto-restart":
        state, note = "failed", "keeps restarting"
    elif unit.get("ActiveState") == "failed":
        state, note = "failed", f"ended with: {unit.get('Result', '')}"
    elif unit.get("ActiveState") == "activating":
        state, note = "starting", None
    elif unit.get("ActiveState") in {"active", "reloading", "deactivating"}:
        state, note = "on", None
    else:
        state, note = "off", None
    return ServiceState(
        id=switch.id,
        title=switch.title,
        purpose=switch.purpose,
        group=switch.group,
        state=state,
        guarded=switch.guarded,
        since=_since(unit),
        next_run_at=next_run_at,
        note=note,
    )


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
    if not switches:
        return ()
    for switch in switches:
        _check_unit(switch.unit)
    units = [switch.unit for switch in switches]
    result = run((*SHOW_COMMAND, *units), READ_TIMEOUT_SECONDS)
    _check_result(result)
    parsed = parse_show(result.out)
    if len(parsed) != len(switches):
        raise SourceError(f"systemctl show returned {len(parsed)} units for {len(switches)} requested")
    timer_units = [unit for unit in units if unit.endswith(".timer")]
    next_runs = _timer_next_runs(timer_units, run) if timer_units else {}
    return tuple(
        describe(switch, unit, next_runs.get(switch.unit))
        for switch, unit in zip(switches, parsed, strict=True)
    )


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
    switch = next((candidate for candidate in switches if candidate.id == service_id), None)
    if switch is None:
        raise UnknownService(f"unknown service: {service_id}")
    if switch.guarded and not on and not confirmed:
        raise NotConfirmed(f"guarded service needs confirmation: {service_id}")
    _check_unit(switch.unit)
    action = "enable" if on else "disable"
    try:
        result = run(("systemctl", "--user", action, "--now", "--", switch.unit), SWITCH_TIMEOUT_SECONDS)
    except SourceError as error:
        raise SwitchRefused(str(error)) from error
    if result.code != 0:
        message = result.err.strip()
        raise SwitchRefused(message if message else f"systemctl ended with code {result.code}")
    return read_services((switch,), run)[0]


def _check_unit(unit: str) -> None:
    """Raise ValueError unless `unit` matches UNIT_NAME in full."""
    if not UNIT_NAME.fullmatch(unit):
        raise ValueError(f"invalid unit name: {unit}")


def _check_result(result: CommandResult) -> None:
    """Raise SourceError when `result` did not end with code 0."""
    if result.code == 0:
        return
    message = result.err.strip()
    if message:
        raise SourceError(f"systemctl failed: {message}")
    raise SourceError(f"systemctl failed: exit code {result.code}")


def _since(unit: Mapping[str, str]) -> datetime | None:
    """StateChangeTimestamp as an aware UTC datetime, or None when it is empty, absent or malformed."""
    raw = unit.get("StateChangeTimestamp", "")
    if not raw.startswith("@"):
        return None
    try:
        seconds = int(raw[1:])
    except ValueError:
        return None
    try:
        return datetime.fromtimestamp(seconds, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _timer_next_runs(timer_units: Sequence[str], run: Run) -> dict[str, datetime]:
    """The next run of each timer unit in `timer_units`, from one list-timers command."""
    result = run((*TIMERS_COMMAND, *timer_units), READ_TIMEOUT_SECONDS)
    _check_result(result)
    try:
        data = json.loads(result.out)
    except json.JSONDecodeError as error:
        raise SourceError(f"timer list is not JSON: {error}") from error
    if not isinstance(data, list):
        raise SourceError("timer list is not a list")
    next_runs: dict[str, datetime] = {}
    for entry in data:
        unit, moment = _timer_entry(entry)
        if moment is not None:
            next_runs[unit] = moment
    return next_runs


def _timer_entry(entry: Any) -> tuple[str, datetime | None]:
    """One timer-list object as (unit, next run), or SourceError when it is not of that shape."""
    if not isinstance(entry, Mapping):
        raise SourceError("timer list entry is not an object")
    if "unit" not in entry or "next" not in entry:
        raise SourceError("timer list entry needs 'unit' and 'next'")
    unit = entry["unit"]
    next_value = entry["next"]
    if not isinstance(unit, str) or not unit:
        raise SourceError("timer list entry has no unit name")
    if isinstance(next_value, bool) or not isinstance(next_value, int | None):
        raise SourceError(f"timer {unit} has no whole number for 'next'")
    if next_value is None or next_value <= 0:
        return unit, None
    try:
        return unit, datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=next_value)
    except OverflowError:
        raise SourceError(f"timer {unit} has a 'next' that is too large") from None
