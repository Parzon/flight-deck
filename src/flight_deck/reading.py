"""A reading: a value with the time it was taken, or the reason why there is none.

No number is safer than an old one, so a source never returns a guess or its last value. It returns
what it has just measured, or raises `SourceError` with a reason. `state` turns either into a `Reading`.
"""

from collections.abc import Mapping
from dataclasses import dataclass, fields, is_dataclass
from datetime import UTC, date, datetime
from typing import Any


class SourceError(Exception):
    """Why a source has no value right now, in words for the owner: "nvidia-smi timed out after 1 s"."""


@dataclass(frozen=True)
class Reading[T]:
    """Either `ok` with a `value`, or not ok with a `why`. `at` is when it was taken, in UTC."""

    ok: bool
    at: datetime
    value: T | None = None
    why: str | None = None


def taken(value: object, at: datetime) -> Reading[Any]:
    """A reading that worked."""
    return Reading(ok=True, at=at, value=value)


def missing(why: str, at: datetime) -> Reading[Any]:
    """A reading that did not work, and why."""
    return Reading(ok=False, at=at, why=why)


def iso_time(moment: datetime) -> str:
    """`moment` in UTC to the second, as the panel expects it: "2026-12-29T00:30:00Z".

    Raises ValueError for a datetime without a time zone, because it could mean any of 24 moments.
    """
    if moment.tzinfo is None:
        raise ValueError(f"a time without a time zone: {moment.isoformat()}")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_json(value: object) -> Any:
    """`value` as something json.dumps accepts.

    A Reading becomes {"ok": true, "at", "value"} or {"ok": false, "at", "why"}. Other dataclasses become
    objects with their field names, datetimes become `iso_time`, dates "2026-12-29", tuples become lists.
    Raises TypeError for anything else, so that a mistake is seen here and not in the browser.
    """
    if value is None or isinstance(value, str | int | float):
        return value
    if isinstance(value, Reading):
        rest = {"value": to_json(value.value)} if value.ok else {"why": value.why}
        return {"ok": value.ok, "at": iso_time(value.at), **rest}
    if isinstance(value, date):  # a datetime is a date too
        return iso_time(value) if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, list | tuple):
        return [to_json(entry) for entry in value]
    if isinstance(value, Mapping):
        return {str(key): to_json(entry) for key, entry in value.items()}
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: to_json(getattr(value, field.name)) for field in fields(value)}
    raise TypeError(f"cannot send a {type(value).__name__} to the panel")
