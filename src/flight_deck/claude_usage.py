"""Tokens used by Claude Code today, counted from its transcripts.

Claude Code appends one JSON object per line to a file per session (and per sub-agent) and keeps them for weeks:
gigabytes in total, single files of nearly 1 GB. So files are read by position: each byte once, and nothing
written before today. Only times, ids and token counts are looked at. The text of a conversation is never kept,
returned or logged.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BLOCK_BYTES = 1024 * 1024
ACTIVE_FOR = timedelta(minutes=5)

type ReadBytes = Callable[[Path, int, int], bytes]
"""read_bytes(path, offset, size): up to `size` bytes from `offset`, fewer at the end of the file."""


@dataclass(frozen=True)
class ClaudeUsage:
    """Today's tokens. `input_tokens_today` are those that had to be read anew, cached ones are apart."""

    output_tokens_today: int
    input_tokens_today: int
    cache_read_tokens_today: int
    active_sessions: int


@dataclass(frozen=True)
class Message:
    """The token counts of one API message, and when and in which session it was seen."""

    id: str
    session: str
    at: datetime
    input_tokens: int
    cache_read_tokens: int
    output_tokens: int


def read_bytes(path: Path, offset: int, size: int) -> bytes:
    """The real `ReadBytes`."""
    raise NotImplementedError


def line_time(line: bytes) -> datetime | None:
    """The "timestamp" of a transcript line, such as "2026-12-28T12:51:02.933Z", in UTC.

    None when the line is not a JSON object or has no such text; many lines have none.
    """
    raise NotImplementedError


def parse_message(line: bytes) -> Message | None:
    """The message in a transcript line, or None when the line holds none.

        {"type": "assistant", "sessionId": "s-1", "timestamp": "2026-12-28T12:51:02.933Z",
         "message": {"id": "msg_1", "usage": {"input_tokens": 2, "cache_creation_input_tokens": 39702,
                                              "cache_read_input_tokens": 19761, "output_tokens": 15826}}}

    A line counts when its type is "assistant", it has a timestamp, and its message has an id and a usage object.
    `input_tokens` is input_tokens plus cache_creation_input_tokens: both were read by the model and not taken from
    the cache. A count that is absent or null is 0, an absent sessionId is "". Never raises.
    """
    raise NotImplementedError


def find_start(path: Path, size: int, midnight: datetime, read: ReadBytes) -> int:
    """Where reading a file of `size` bytes has to begin to see everything written since `midnight`.

    Goes backwards from the end in blocks of BLOCK_BYTES (the block at the start of the file can be shorter) and
    stops at the first block that has at least one complete line with a time, all of them earlier than `midnight`.
    The result is the beginning of the first line that starts after that block's start, or 0 when no block is like
    that. A line that crosses a block border may be ignored for the decision.

    One early time is not enough to stop: Claude Code sometimes appends older lines, hours late.
    Never reads more than BLOCK_BYTES at a time.
    """
    raise NotImplementedError


class UsageReader:
    """Counts today's tokens in every "*.jsonl" file below `root`, at any depth.

    Remembers for each file how far it has read, and today's messages. One `read` runs at a time.
    """

    def __init__(self, root: Path, time_zone: ZoneInfo, read: ReadBytes = read_bytes) -> None:
        raise NotImplementedError

    def read(self, now: datetime) -> ClaudeUsage:
        """Read what was added since the last call and return the totals of the local day of `now`.

        Which bytes are read:
          - A file never read before and last changed before today's local midnight is not opened at all. It is
            looked at again when it changes.
          - Another file never read before is read from `find_start` on.
          - A file read before is read from where the last call stopped; when it has not grown, not at all. When it
            is now shorter than that, it has been replaced, and is treated as never read before.
          - Only complete lines are used. The text after the last newline may be half written: the next call begins
            there again.
          - At most BLOCK_BYTES are read at a time. A line can be longer than that.
          - A file that disappears between listing and reading is ignored.

        What is counted:
          - Messages (`parse_message`) whose time falls on the local day of `now`. When the day changes, the totals
            start again at 0.
          - Each message id once, also when it is repeated on several lines, in several calls or in several files:
            Claude Code writes one line for each part of an answer, all with the same id and usage. When the counts
            differ, the largest of each kind counts.
          - `active_sessions` is the number of different sessions with a message in the last ACTIVE_FOR, the exact
            limit included. Sub-agents carry the id of their session.

        Raises SourceError when `root` is not a folder.
        """
        raise NotImplementedError
