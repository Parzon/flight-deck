"""Uptime, load, memory and disk of the machine, from the text of /proc.

Memory in use is what programs could not get back: total minus "available". Linux fills free memory with
file caches, so total minus "free" would always look nearly full.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from flight_deck.reading import SourceError

BYTES_PER_GIB = 1024**3


@dataclass(frozen=True)
class Host:
    """The machine as a whole."""

    uptime_seconds: int
    load_1m: float
    cores: int
    memory_used_mib: int
    memory_total_mib: int
    disk_free_gib: float
    disk_total_gib: float


def parse_uptime(text: str) -> int:
    """Whole seconds since the start, rounded down, from "22723.14 516212.48".

    Raises SourceError when the first word is not a number or there is none.
    """
    return math.floor(_first_number(text, "uptime"))


def parse_load(text: str) -> float:
    """The load of the last minute, from "2.09 2.51 2.52 3/1308 210851".

    Raises SourceError when the first word is not a number or there is none.
    """
    return _first_number(text, "loadavg")


def parse_memory(text: str) -> tuple[int, int]:
    """(used, total) in MiB, from the text of /proc/meminfo:

        MemTotal:       64908752 kB
        MemFree:          722916 kB
        MemAvailable:   54772048 kB

    Used is MemTotal minus MemAvailable. "kB" there means 1,024 bytes. Both results are rounded down, after
    the subtraction. The lines may come in any order, among others.

    Raises SourceError naming the line that is absent or has no whole number.
    """
    total_kilobytes = _memory_kilobytes(text, "MemTotal")
    available_kilobytes = _memory_kilobytes(text, "MemAvailable")
    return ((total_kilobytes - available_kilobytes) // 1024, total_kilobytes // 1024)


def read_host(
    proc: Path, disk: Path, *, disk_usage: Callable[[Path], tuple[int, int, int]], cores: int
) -> Host:
    """Read `proc`/uptime, `proc`/loadavg and `proc`/meminfo, and ask `disk_usage(disk)`.

    `disk_usage` returns (total, used, free) in bytes, like shutil.disk_usage. The two disk numbers are in
    GiB, rounded to one decimal. `cores` is passed through.

    Raises SourceError as the parsers do, and when a file or the disk cannot be read: the message names the
    path and the reason.
    """
    uptime_seconds = parse_uptime(_read_text(proc / "uptime"))
    load_1m = parse_load(_read_text(proc / "loadavg"))
    memory_used_mib, memory_total_mib = parse_memory(_read_text(proc / "meminfo"))
    disk_free_gib, disk_total_gib = _disk_gib(disk, disk_usage)
    return Host(
        uptime_seconds=uptime_seconds,
        load_1m=load_1m,
        cores=cores,
        memory_used_mib=memory_used_mib,
        memory_total_mib=memory_total_mib,
        disk_free_gib=disk_free_gib,
        disk_total_gib=disk_total_gib,
    )


def _first_number(text: str, source: str) -> float:
    """The first word of `text` as a finite number, or SourceError naming `source`."""
    words = text.split()
    if not words:
        raise SourceError(f"no number in {source}: {text!r}")
    try:
        value = float(words[0])
    except ValueError:
        raise SourceError(f"first word in {source} is not a number: {words[0]!r}") from None
    if not math.isfinite(value):
        raise SourceError(f"first word in {source} is not a number: {words[0]!r}")
    return value


def _memory_kilobytes(text: str, name: str) -> int:
    """The whole number on the `name` line of meminfo text, or SourceError naming the line."""
    for line in text.splitlines():
        key, separator, rest = line.partition(":")
        if not separator or key.strip() != name:
            continue
        words = rest.split()
        if not words:
            raise SourceError(f"{name} has no whole number")
        try:
            return int(words[0])
        except ValueError:
            raise SourceError(f"{name} has no whole number: {words[0]!r}") from None
    raise SourceError(f"missing {name} line")


def _read_text(path: Path) -> str:
    """The text of `path`, or SourceError naming the path and the reason it cannot be read."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise SourceError(f"{path} cannot be read: {error}") from error


def _disk_gib(disk: Path, disk_usage: Callable[[Path], tuple[int, int, int]]) -> tuple[float, float]:
    """(free, total) in GiB rounded to one decimal, or SourceError naming the disk and the reason."""
    try:
        total_bytes, _used_bytes, free_bytes = disk_usage(disk)
        return (round(free_bytes / BYTES_PER_GIB, 1), round(total_bytes / BYTES_PER_GIB, 1))
    except OSError as error:
        raise SourceError(f"{disk} cannot be read: {error}") from error
    except (TypeError, ValueError) as error:
        raise SourceError(f"{disk} cannot be read: {error}") from error
