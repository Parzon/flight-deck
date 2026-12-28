"""Tokens used by Claude Code today, counted from its transcripts.

Claude Code appends one JSON object per line to a file per session (and per sub-agent) and keeps them for weeks:
gigabytes in total, single files of nearly 1 GB. So files are read by position: each byte once, and nothing
written before today. Only times, ids and token counts are looked at. The text of a conversation is never kept,
returned or logged.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from flight_deck.reading import SourceError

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
    with path.open("rb") as file:
        file.seek(offset)
        return file.read(size)


def _load_object(line: bytes) -> dict[str, Any] | None:
    try:
        value = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (ValueError, OverflowError):
        return None
    if parsed.tzinfo is None:
        return None
    try:
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError):
        return None


def _token_count(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float) and value.is_integer():
        return max(0, int(value))
    return 0


def line_time(line: bytes) -> datetime | None:
    """The "timestamp" of a transcript line, such as "2026-12-28T12:51:02.933Z", in UTC.

    None when the line is not a JSON object or has no such text; many lines have none.
    """
    entry = _load_object(line)
    if entry is None:
        return None
    return _parse_timestamp(entry.get("timestamp"))


def parse_message(line: bytes) -> Message | None:
    """The message in a transcript line, or None when the line holds none.

        {"type": "assistant", "sessionId": "s-1", "timestamp": "2026-12-28T12:51:02.933Z",
         "message": {"id": "msg_1", "usage": {"input_tokens": 2, "cache_creation_input_tokens": 39702,
                                              "cache_read_input_tokens": 19761, "output_tokens": 15826}}}

    A line counts when its type is "assistant", it has a timestamp, and its message has an id and a usage object.
    `input_tokens` is input_tokens plus cache_creation_input_tokens: both were read by the model and not taken from
    the cache. A count that is absent or null is 0, an absent sessionId is "". Never raises.
    """
    entry = _load_object(line)
    if entry is None or entry.get("type") != "assistant":
        return None
    at = _parse_timestamp(entry.get("timestamp"))
    if at is None:
        return None
    message_value = entry.get("message")
    if not isinstance(message_value, dict):
        return None
    message_id = message_value.get("id")
    if not isinstance(message_id, str) or not message_id:
        return None
    usage = message_value.get("usage")
    if not isinstance(usage, dict):
        return None
    session_value = entry.get("sessionId")
    session = session_value if isinstance(session_value, str) else ""
    return Message(
        id=message_id,
        session=session,
        at=at,
        input_tokens=_token_count(usage.get("input_tokens"))
        + _token_count(usage.get("cache_creation_input_tokens")),
        cache_read_tokens=_token_count(usage.get("cache_read_input_tokens")),
        output_tokens=_token_count(usage.get("output_tokens")),
    )


def find_start(path: Path, size: int, midnight: datetime, read: ReadBytes) -> int:
    """Where reading a file of `size` bytes has to begin to see everything written since `midnight`.

    Goes backwards from the end in blocks of BLOCK_BYTES (the block at the start of the file can be shorter) and
    stops at the first block that has at least one complete line with a time, all of them earlier than `midnight`.
    The result is the beginning of the first line that starts after that block's start, or 0 when no block is like
    that. A line that crosses a block border may be ignored for the decision.

    One early time is not enough to stop: Claude Code sometimes appends older lines, hours late.
    Never reads more than BLOCK_BYTES at a time.
    """
    if size <= 0:
        return 0
    end = size
    while end > 0:
        start = max(0, end - BLOCK_BYTES)
        block = read(path, start, end - start)
        if _block_is_all_old(block, start, midnight):
            return _first_line_start(block, start)
        end = start
    return 0


def _block_is_all_old(block: bytes, start: int, midnight: datetime) -> bool:
    # Only newline-terminated segments are complete lines; the last segment
    # is unterminated, and the first segment crosses the border when start > 0.
    segments = block.split(b"\n")[:-1]
    if start > 0 and segments:
        segments = segments[1:]
    times = [moment for segment in segments if (moment := line_time(segment)) is not None]
    return bool(times) and all(moment < midnight for moment in times)


def _first_line_start(block: bytes, start: int) -> int:
    if start == 0:
        return 0
    newline_index = block.find(b"\n")
    if newline_index < 0:
        return start
    return start + newline_index + 1


class UsageReader:
    """Counts today's tokens in every "*.jsonl" file below `root`, at any depth.

    Remembers for each file how far it has read, and today's messages. One `read` runs at a time.
    """

    def __init__(self, root: Path, time_zone: ZoneInfo, read: ReadBytes = read_bytes) -> None:
        self._root = root
        self._time_zone = time_zone
        self._read = read
        self._positions: dict[Path, int] = {}
        self._messages: dict[str, Message] = {}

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
        if not self._root.is_dir():
            raise SourceError(f"{self._root} is not a folder")
        midnight = _midnight_utc(now, self._time_zone)
        try:
            paths = sorted(self._root.rglob("*.jsonl"))
        except OSError as error:
            raise SourceError(f"{self._root} cannot be listed: {error}") from error
        for path in paths:
            self._read_one(path, midnight)
        return _today_usage(self._messages, now, self._time_zone)

    def _read_one(self, path: Path, midnight: datetime) -> None:
        try:
            stat_result = path.stat()
        except OSError:
            return
        size = stat_result.st_size
        known_position = self._positions.get(path)
        if known_position is not None and size < known_position:
            del self._positions[path]
            known_position = None
        start: int | None
        if known_position is not None:
            if size == known_position:
                return
            start = known_position
        else:
            try:
                start = self._start_for_new_file(path, size, midnight, stat_result.st_mtime)
            except OSError:
                return
            if start is None:
                return
        try:
            messages, new_position = self._read_complete_lines(path, start, size)
        except OSError:
            return
        for message in messages:
            self._store_message(message)
        self._positions[path] = new_position

    def _start_for_new_file(
        self, path: Path, size: int, midnight: datetime, changed_at_epoch: float
    ) -> int | None:
        if datetime.fromtimestamp(changed_at_epoch, tz=UTC) < midnight:
            return None
        return find_start(path, size, midnight, self._read)

    def _read_complete_lines(self, path: Path, start: int, size: int) -> tuple[list[Message], int]:
        messages: list[Message] = []
        pending = bytearray()
        position = start
        offset = start
        while offset < size:
            chunk = self._read(path, offset, min(BLOCK_BYTES, size - offset))
            if not chunk:
                break
            offset += len(chunk)
            pending.extend(chunk)
            while True:
                newline_index = pending.find(b"\n")
                if newline_index < 0:
                    break
                line = bytes(pending[: newline_index + 1])
                del pending[: newline_index + 1]
                position += newline_index + 1
                message = parse_message(line)
                if message is not None:
                    messages.append(message)
        return messages, position

    def _store_message(self, message: Message) -> None:
        existing = self._messages.get(message.id)
        if existing is None:
            self._messages[message.id] = message
            return
        self._messages[message.id] = Message(
            id=existing.id,
            session=existing.session,
            at=existing.at,
            input_tokens=max(existing.input_tokens, message.input_tokens),
            cache_read_tokens=max(existing.cache_read_tokens, message.cache_read_tokens),
            output_tokens=max(existing.output_tokens, message.output_tokens),
        )


def _midnight_utc(now: datetime, time_zone: ZoneInfo) -> datetime:
    local_day = now.astimezone(time_zone).date()
    return datetime(local_day.year, local_day.month, local_day.day, tzinfo=time_zone).astimezone(UTC)


def _today_usage(messages: dict[str, Message], now: datetime, time_zone: ZoneInfo) -> ClaudeUsage:
    local_day = now.astimezone(time_zone).date()
    earliest = now - ACTIVE_FOR
    output_tokens = 0
    input_tokens = 0
    cache_read_tokens = 0
    active_sessions: set[str] = set()
    for message in messages.values():
        if message.at.astimezone(time_zone).date() == local_day:
            output_tokens += message.output_tokens
            input_tokens += message.input_tokens
            cache_read_tokens += message.cache_read_tokens
        if earliest <= message.at <= now and message.session:
            active_sessions.add(message.session)
    return ClaudeUsage(
        output_tokens_today=output_tokens,
        input_tokens_today=input_tokens,
        cache_read_tokens_today=cache_read_tokens,
        active_sessions=len(active_sessions),
    )
