"""Uptime, load, memory and disk of the machine, from the text of /proc.

Memory in use is what programs could not get back: total minus "available". Linux fills free memory with
file caches, so total minus "free" would always look nearly full.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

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
    raise NotImplementedError


def parse_load(text: str) -> float:
    """The load of the last minute, from "2.09 2.51 2.52 3/1308 210851".

    Raises SourceError when the first word is not a number or there is none.
    """
    raise NotImplementedError


def parse_memory(text: str) -> tuple[int, int]:
    """(used, total) in MiB, from the text of /proc/meminfo:

        MemTotal:       64908752 kB
        MemFree:          722916 kB
        MemAvailable:   54772048 kB

    Used is MemTotal minus MemAvailable. "kB" there means 1,024 bytes. Both results are rounded down, after
    the subtraction. The lines may come in any order, among others.

    Raises SourceError naming the line that is absent or has no whole number.
    """
    raise NotImplementedError


def read_host(
    proc: Path, disk: Path, *, disk_usage: Callable[[Path], tuple[int, int, int]], cores: int
) -> Host:
    """Read `proc`/uptime, `proc`/loadavg and `proc`/meminfo, and ask `disk_usage(disk)`.

    `disk_usage` returns (total, used, free) in bytes, like shutil.disk_usage. The two disk numbers are in
    GiB, rounded to one decimal. `cores` is passed through.

    Raises SourceError as the parsers do, and when a file or the disk cannot be read: the message names the
    path and the reason.
    """
    raise NotImplementedError
