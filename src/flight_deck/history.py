"""Store samples for the graphs and the token totals of each day, in one SQLite file.

Nothing important lives here. If the file is damaged, the graphs start again and everything else goes on.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path

from flight_deck.model_server import DayTotals

SCHEMA_VERSION = 1
KEEP = timedelta(days=14)
MOST_POINTS = 240
POINTS_PER_MINUTE = 4
"""One point per 15 s at most: samples come every 10 s, so a shorter step would show gaps that are not there."""

MOST_MINUTES = 14 * 24 * 60
METRICS = (
    "gpu.memory_used_mib",
    "gpu.utilization_percent",
    "gpu.temperature_c",
    "gpu.power_watts",
    "model.output_tokens_per_second",
    "host.load_1m",
)

SCHEMA = (
    "CREATE TABLE samples (metric TEXT NOT NULL, at_ms INTEGER NOT NULL, value REAL NOT NULL,"
    " PRIMARY KEY (metric, at_ms)) WITHOUT ROWID",
    "CREATE TABLE token_days (day TEXT PRIMARY KEY, output_tokens INTEGER NOT NULL, prompt_tokens INTEGER NOT NULL,"
    " output_counter INTEGER NOT NULL, prompt_counter INTEGER NOT NULL) WITHOUT ROWID",
)
"""Version 1. `at_ms` is milliseconds since 1970 in UTC, `day` is "2026-12-29"."""


class HistoryError(Exception):
    """The history file cannot be used as it is, and is left untouched."""


class History:
    """The history file. Every method may be called from several threads at once."""

    def __init__(self, path: Path) -> None:
        """Open or create the file, and its folder if needed, in WAL mode.

        The version is SQLite's `user_version`. A new file (version 0) gets SCHEMA and SCHEMA_VERSION in one
        transaction, so a power cut leaves either nothing or all of it. Opening an existing file again changes
        nothing in it.

        A file that is damaged or not a database (SQLite says SQLITE_NOTADB or SQLITE_CORRUPT when it is opened) is
        renamed to its name plus ".damaged", replacing an older one, and its "-wal" and "-shm" files are removed;
        then a new file is started. No other error does this: a locked file is not a damaged one.

        Raises HistoryError when the version is higher than SCHEMA_VERSION: a newer program made the file.
        """
        raise NotImplementedError

    def close(self) -> None:
        """Close the file. Nothing else may be called afterwards."""
        raise NotImplementedError

    def add(self, at: datetime, numbers: Mapping[str, float | None]) -> None:
        """Store one sample of each metric in `numbers`, and delete all samples older than KEEP before `at`.

        None, NaN and infinities are not stored: they become gaps. A second value for the same metric and the same
        millisecond replaces the first, so adding a sample twice changes nothing. All of it is one transaction:
        if anything goes wrong, nothing has changed.

        Raises ValueError for a name that is not in METRICS, before changing anything.
        """
        raise NotImplementedError

    def points(self, metric: str, minutes: int, now: datetime) -> list[tuple[datetime, float | None]]:
        """The last `minutes` minutes of a metric as evenly spaced points, oldest first.

        There are `minutes` * POINTS_PER_MINUTE points, but at most MOST_POINTS. They are `minutes` / count apart and
        the last one is at `now`, in UTC. The value of a point is the average of the samples after the previous
        point's time and up to its own time, its own included; None when there are none. The first point covers the
        same length of time as the others.

        Raises ValueError for a name that is not in METRICS, and for `minutes` below 1 or above MOST_MINUTES.
        """
        raise NotImplementedError

    def save_totals(self, totals: DayTotals) -> None:
        """Store the totals of `totals.day`, replacing what is stored for that day. Other days are kept."""
        raise NotImplementedError

    def load_totals(self) -> DayTotals | None:
        """The totals of the latest day that is stored, exactly as they were saved, or None."""
        raise NotImplementedError
