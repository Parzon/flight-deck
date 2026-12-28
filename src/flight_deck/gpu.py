"""Turn nvidia-smi output into GPU numbers and who holds the memory.

nvidia-smi writes "[N/A]" or "[Not Supported]" where a card cannot tell. Such a number is None here: the
panel then crosses out that one instrument and keeps the others.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from flight_deck.outside import Run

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
    raise NotImplementedError


def parse_holders(text: str) -> tuple[Holder, ...]:
    """Read the output of HOLDERS_COMMAND: "pid, program path, memory" per line, no line when nobody holds any.

        137674, /home/owner/llama/llama-server, 27904

    The path may itself contain commas and spaces, so the pid is what comes before the first comma and the
    memory what comes after the last. `name` is the part of the path after its last "/" (the whole text if
    there is no "/"). Two processes with the same name stay two entries. A line without a memory number is
    left out, and so are blank lines. Sorted by memory, largest first, then by name.
    """
    raise NotImplementedError


def read_mode(mode_file: Path) -> str:
    """ "media" when the file holds that word, ignoring white space around it; "code" in every other case, also
    when there is no file. The stack's own scripts read the file the same way.
    """
    raise NotImplementedError


def read_gpu(run: Run, mode_file: Path) -> Gpu:
    """Run CARD_COMMAND and HOLDERS_COMMAND, each with TIMEOUT_SECONDS, and put the answers together.

    Raises SourceError as the parsers and `run` do, and when either command ends with a code other than 0:
    "nvidia-smi failed: " and the first line it wrote that is not blank, looking at `err` first and then at
    `out`, because nvidia-smi writes its own errors to standard output. With no such line: "nvidia-smi
    failed: exit code N".
    """
    raise NotImplementedError
