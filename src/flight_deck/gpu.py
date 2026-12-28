"""Turn nvidia-smi output into GPU numbers and who holds the memory.

nvidia-smi writes "[N/A]" or "[Not Supported]" where a card cannot tell. Such a number is None here: the
panel then crosses out that one instrument and keeps the others.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from flight_deck.outside import CommandResult, Run
from flight_deck.reading import SourceError

TIMEOUT_SECONDS = 1.0
CARD_COMMAND: Sequence[str] = (
    "nvidia-smi",
    "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw,power.limit",
    "--format=csv,noheader,nounits",
)
HOLDERS_COMMAND: Sequence[str] = (
    "nvidia-smi",
    "--query-compute-apps=pid,process_name,used_memory",
    "--format=csv,noheader,nounits",
)


@dataclass(frozen=True)
class Holder:
    """One process that holds GPU memory. `name` is the last part of its program's path."""

    name: str
    memory_mib: int


@dataclass(frozen=True)
class Gpu:
    """The first card. `mode` is "code" or "media". `holders` are sorted, largest first."""

    name: str
    memory_used_mib: int
    memory_total_mib: int
    utilization_percent: int | None
    temperature_c: int | None
    power_watts: float | None
    power_limit_watts: float | None
    mode: str
    holders: tuple[Holder, ...]


def parse_card(text: str, holders: tuple[Holder, ...], mode: str) -> Gpu:
    """Read the output of CARD_COMMAND, for example

        NVIDIA RTX 6000 Ada Generation, 40376, 49140, 100, 86, 298.54, 300.00

    With several cards there is one line each; only the first line that is not blank is used. A field that
    is not a number becomes None, except the two memory numbers, which are required. Whole-number fields
    written with decimals ("86.0") are rounded to the nearest whole number.

    Raises SourceError when there is no line, when the first line does not have exactly seven fields, or
    when either memory number is not a number. The message contains the line.
    """
    line = next((candidate for candidate in text.splitlines() if candidate.strip()), None)
    if line is None:
        raise SourceError(f"no card line in nvidia-smi output: {text!r}")
    fields = [field.strip() for field in line.split(",")]
    if len(fields) != 7:
        raise SourceError(f"expected seven fields in card line: {line}")
    memory_used_mib = _whole_or_none(fields[1])
    memory_total_mib = _whole_or_none(fields[2])
    if memory_used_mib is None or memory_total_mib is None:
        raise SourceError(f"memory number missing in card line: {line}")
    return Gpu(
        name=fields[0],
        memory_used_mib=memory_used_mib,
        memory_total_mib=memory_total_mib,
        utilization_percent=_whole_or_none(fields[3]),
        temperature_c=_whole_or_none(fields[4]),
        power_watts=_float_or_none(fields[5]),
        power_limit_watts=_float_or_none(fields[6]),
        mode=mode,
        holders=holders,
    )


def parse_holders(text: str) -> tuple[Holder, ...]:
    """Read the output of HOLDERS_COMMAND: "pid, program path, memory" per line, no line when nobody holds any.

        137674, /home/owner/llama/llama-server, 27904

    The path may itself contain commas and spaces, so the pid is what comes before the first comma and the
    memory what comes after the last. `name` is the part of the path after its last "/" (the whole text if
    there is no "/"). Two processes with the same name stay two entries. A line without a memory number is
    left out, and so are blank lines. Sorted by memory, largest first, then by name.
    """
    holders: list[Holder] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        first_comma = line.find(",")
        last_comma = line.rfind(",")
        if first_comma < 0 or first_comma == last_comma:
            continue
        memory_mib = _whole_or_none(line[last_comma + 1 :].strip())
        if memory_mib is None:
            continue
        path = line[first_comma + 1 : last_comma].strip()
        holders.append(Holder(name=_name(path), memory_mib=memory_mib))
    return tuple(sorted(holders, key=lambda holder: (-holder.memory_mib, holder.name)))


def read_mode(mode_file: Path) -> str:
    """ "media" when the file holds that word, ignoring white space around it; "code" in every other case, also
    when there is no file. The stack's own scripts read the file the same way.
    """
    try:
        content = mode_file.read_text()
    except (OSError, UnicodeDecodeError):
        return "code"
    return "media" if content.strip() == "media" else "code"


def read_gpu(run: Run, mode_file: Path) -> Gpu:
    """Run CARD_COMMAND and HOLDERS_COMMAND, each with TIMEOUT_SECONDS, and put the answers together.

    Raises SourceError as the parsers and `run` do, and when either command ends with a code other than 0:
    "nvidia-smi failed: " and the first line it wrote that is not blank, looking at `err` first and then at
    `out`, because nvidia-smi writes its own errors to standard output. With no such line: "nvidia-smi
    failed: exit code N".
    """
    card_result = run(CARD_COMMAND, TIMEOUT_SECONDS)
    _check_result(card_result)
    holders_result = run(HOLDERS_COMMAND, TIMEOUT_SECONDS)
    _check_result(holders_result)
    return parse_card(card_result.out, parse_holders(holders_result.out), read_mode(mode_file))


def _name(path: str) -> str:
    """The part of `path` after its last "/", or the whole text when there is no "/"."""
    return path.rsplit("/", maxsplit=1)[-1]


def _float_or_none(field: str) -> float | None:
    """`field` as a number, or None when it is not one: "[N/A]", "[Not Supported]" and "nan" included."""
    try:
        value = float(field)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _whole_or_none(field: str) -> int | None:
    """`field` as a whole number rounded to the nearest, or None when it is not a number."""
    value = _float_or_none(field)
    if value is None:
        return None
    return round(value)


def _first_non_blank(text: str) -> str | None:
    """The first line of `text` that is not blank, stripped, or None when there is none."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return None


def _check_result(result: CommandResult) -> None:
    """Raise SourceError when `result` did not end with code 0, naming its first non-blank line."""
    if result.code == 0:
        return
    reason = _first_non_blank(result.err)
    if reason is None:
        reason = _first_non_blank(result.out)
    if reason is not None:
        raise SourceError(f"nvidia-smi failed: {reason}")
    raise SourceError(f"nvidia-smi failed: exit code {result.code}")
