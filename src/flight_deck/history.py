"""Store samples for the graphs and the token totals of each day, in one SQLite file.

Nothing important lives here. If the file is damaged, the graphs start again and everything else goes on.
"""

import math
import sqlite3
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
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

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class HistoryError(Exception):
    """The history file cannot be used as it is, and is left untouched."""


@contextmanager
def _transaction(connection: sqlite3.Connection) -> Iterator[None]:
    """One transaction on `connection`, committed on success and rolled back on any error."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    else:
        connection.execute("COMMIT")


def _is_damaged(error: sqlite3.DatabaseError) -> bool:
    """Whether `error` means the file is damaged or not a database, and no other error does."""
    return getattr(error, "sqlite_errorcode", None) in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT)


def _to_ms(moment: datetime) -> int:
    """`moment` as whole milliseconds since 1970 in UTC, by integer arithmetic only.

    Raises ValueError for a datetime without a time zone, because it could mean any of 24 moments.
    """
    if moment.tzinfo is None:
        raise ValueError(f"a time without a time zone: {moment.isoformat()}")
    delta = moment.astimezone(UTC) - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000 + delta.microseconds // 1_000


def _check_metric(name: str) -> None:
    """Raise ValueError when `name` is not one of the known metrics."""
    if name not in METRICS:
        raise ValueError(f"unknown metric: {name}")


def _quarantine(path: Path) -> None:
    """Rename `path` to its name plus ".damaged", replacing an older one, and remove its "-wal" and "-shm" files."""
    path.replace(path.with_name(f"{path.name}.damaged"))
    for suffix in ("-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)


def _initialise(connection: sqlite3.Connection) -> None:
    """Create SCHEMA and set SCHEMA_VERSION on a new file, in one transaction."""
    with _transaction(connection):
        for statement in SCHEMA:
            connection.execute(statement)
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _open_connection(path: Path) -> sqlite3.Connection:
    """Open `path` in WAL mode and initialise it when it is new. The caller closes it on a damaged file."""
    connection = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    try:
        row = connection.execute("PRAGMA user_version").fetchone()
        version = int(row[0]) if row is not None else 0
        if version > SCHEMA_VERSION:
            raise HistoryError(f"{path} has version {version}, newer than {SCHEMA_VERSION}")
        connection.execute("PRAGMA journal_mode = WAL").fetchone()
        if version == 0:
            _initialise(connection)
    except BaseException:
        connection.close()
        raise
    return connection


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
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._connection = _open_connection(path)
        except sqlite3.DatabaseError as error:
            if not _is_damaged(error):
                raise
            _quarantine(path)
            self._connection = _open_connection(path)

    def close(self) -> None:
        """Close the file. Nothing else may be called afterwards."""
        with self._lock:
            self._connection.close()

    def add(self, at: datetime, numbers: Mapping[str, float | None]) -> None:
        """Store one sample of each metric in `numbers`, and delete all samples older than KEEP before `at`.

        None, NaN and infinities are not stored: they become gaps. A second value for the same metric and the same
        millisecond replaces the first, so adding a sample twice changes nothing. All of it is one transaction:
        if anything goes wrong, nothing has changed.

        Raises ValueError for a name that is not in METRICS, before changing anything.
        """
        for name in numbers:
            _check_metric(name)
        at_ms = _to_ms(at)
        cutoff_ms = _to_ms(at - KEEP)
        rows: list[tuple[str, int, float]] = []
        for name, value in numbers.items():
            if value is None or not math.isfinite(value):
                continue
            rows.append((name, at_ms, value))
        with self._lock, _transaction(self._connection):
            self._connection.executemany(
                "INSERT INTO samples (metric, at_ms, value) VALUES (?, ?, ?)"
                " ON CONFLICT (metric, at_ms) DO UPDATE SET value = excluded.value",
                rows,
            )
            self._connection.execute("DELETE FROM samples WHERE at_ms < ?", (cutoff_ms,))

    def points(self, metric: str, minutes: int, now: datetime) -> list[tuple[datetime, float | None]]:
        """The last `minutes` minutes of a metric as evenly spaced points, oldest first.

        There are `minutes` * POINTS_PER_MINUTE points, but at most MOST_POINTS. They are `minutes` / count apart and
        the last one is at `now`, in UTC. The value of a point is the average of the samples after the previous
        point's time and up to its own time, its own included; None when there are none. The first point covers the
        same length of time as the others.

        Raises ValueError for a name that is not in METRICS, and for `minutes` below 1 or above MOST_MINUTES.
        """
        _check_metric(metric)
        if minutes < 1 or minutes > MOST_MINUTES:
            raise ValueError(f"minutes must be between 1 and {MOST_MINUTES}: {minutes}")
        now_ms = _to_ms(now)
        count = min(minutes * POINTS_PER_MINUTE, MOST_POINTS)
        step_us = minutes * 60 * 1_000_000 // count
        step_ms = step_us // 1_000
        now_utc = now.astimezone(UTC)
        point_times = [
            now_utc - timedelta(microseconds=step_us * (count - 1 - index)) for index in range(count)
        ]
        boundaries = [now_ms - (count - 1 - index) * step_ms for index in range(count)]
        with self._lock:
            rows = self._connection.execute(
                "SELECT at_ms, value FROM samples WHERE metric = ? AND at_ms > ? AND at_ms <= ? ORDER BY at_ms",
                (metric, boundaries[0] - step_ms, now_ms),
            ).fetchall()
        sums = [0.0] * count
        counts = [0] * count
        index = 0
        for at_ms, value in rows:
            while index < count - 1 and at_ms > boundaries[index]:
                index += 1
            sums[index] += float(value)
            counts[index] += 1
        return [
            (point_time, sums[i] / counts[i] if counts[i] else None)
            for i, point_time in enumerate(point_times)
        ]

    def save_totals(self, totals: DayTotals) -> None:
        """Store the totals of `totals.day`, replacing what is stored for that day. Other days are kept."""
        with self._lock, _transaction(self._connection):
            self._connection.execute(
                "INSERT INTO token_days"
                " (day, output_tokens, prompt_tokens, output_counter, prompt_counter)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT (day) DO UPDATE SET"
                " output_tokens = excluded.output_tokens, prompt_tokens = excluded.prompt_tokens,"
                " output_counter = excluded.output_counter, prompt_counter = excluded.prompt_counter",
                (
                    totals.day.isoformat(),
                    totals.output_tokens,
                    totals.prompt_tokens,
                    totals.output_counter,
                    totals.prompt_counter,
                ),
            )

    def load_totals(self) -> DayTotals | None:
        """The totals of the latest day that is stored, exactly as they were saved, or None."""
        with self._lock:
            row = self._connection.execute(
                "SELECT day, output_tokens, prompt_tokens, output_counter, prompt_counter"
                " FROM token_days ORDER BY day DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return DayTotals(
            day=date.fromisoformat(row[0]),
            output_tokens=int(row[1]),
            prompt_tokens=int(row[2]),
            output_counter=int(row[3]),
            prompt_counter=int(row[4]),
        )
