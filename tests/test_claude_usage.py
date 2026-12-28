import json
import os
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from flight_deck.claude_usage import UsageReader, line_time, parse_message, read_bytes
from flight_deck.reading import SourceError

INDIA = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)


def line(message_id, at=NOW, session="s-1", output=100, fresh=2, written=30, cached=5000, **more):
    usage = {
        "input_tokens": fresh,
        "cache_creation_input_tokens": written,
        "cache_read_input_tokens": cached,
        "output_tokens": output,
        "service_tier": "standard",
    }
    entry = {
        "type": "assistant",
        "sessionId": session,
        "timestamp": at.strftime("%Y-%m-%dT%H:%M:%S.123Z"),
        "message": {"id": message_id, "role": "assistant", "content": [], "usage": usage},
        **more,
    }
    return json.dumps(entry).encode() + b"\n"


def write(path, *lines):
    """Write a transcript that was last changed at NOW, whatever the real clock says."""
    path.write_bytes(b"".join(lines))
    os.utime(path, (NOW.timestamp(), NOW.timestamp()))


class CountingReader:
    """Reads real files and adds up how much was asked for."""

    def __init__(self):
        self.bytes = 0

    def __call__(self, path, offset, size):
        block = read_bytes(path, offset, size)
        self.bytes += len(block)
        return block


@pytest.fixture
def transcript(tmp_path):
    path = tmp_path / "project" / "session.jsonl"
    path.parent.mkdir()
    return path


def test_a_message_line():
    message = parse_message(line("msg_1"))
    assert (message.id, message.session, message.output_tokens) == ("msg_1", "s-1", 100)
    assert (message.input_tokens, message.cache_read_tokens) == (32, 5000)


def test_lines_that_hold_no_message():
    assert parse_message(b'{"type": "user", "timestamp": "2026-12-29T09:00:00.000Z"}\n') is None
    assert parse_message(b'{"type": "assist') is None
    assert line_time(b'{"type": "summary"}\n') is None


def test_a_message_repeated_on_several_lines_counts_once(tmp_path, transcript):
    write(transcript, line("msg_1") + line("msg_1") + line("msg_2", output=7) + line("msg_1"))
    usage = UsageReader(tmp_path, INDIA).read(NOW)
    assert (usage.output_tokens_today, usage.input_tokens_today, usage.cache_read_tokens_today) == (
        107,
        64,
        10000,
    )


def test_only_todays_messages_count(tmp_path, transcript):
    yesterday = datetime(2026, 12, 28, 18, 29, tzinfo=UTC)  # 23:59 in India
    write(transcript, line("old", at=yesterday) + line("new", at=yesterday + timedelta(minutes=2), output=9))
    assert UsageReader(tmp_path, INDIA).read(NOW).output_tokens_today == 9


def test_a_second_reading_reads_only_what_was_added(tmp_path, transcript):
    write(transcript, line("a") * 50)
    counting = CountingReader()
    usage = UsageReader(tmp_path, INDIA, counting)
    usage.read(NOW)
    counting.bytes = 0
    added = line("b", output=5)
    with transcript.open("ab") as file:
        file.write(added)
    assert usage.read(NOW).output_tokens_today == 105
    assert counting.bytes == len(added)
    assert usage.read(NOW).output_tokens_today == 105
    assert counting.bytes == len(added)


def test_a_half_written_line_counts_when_it_is_complete(tmp_path, transcript):
    whole = line("b", output=5)
    write(transcript, line("a") + whole[:60])
    usage = UsageReader(tmp_path, INDIA)
    assert usage.read(NOW).output_tokens_today == 100
    with transcript.open("ab") as file:
        file.write(whole[60:])
    assert usage.read(NOW).output_tokens_today == 105


def test_the_first_reading_of_a_big_file_starts_near_today(tmp_path, transcript):
    old = line("old", at=NOW - timedelta(days=3), padding="x" * 100_000)
    write(transcript, old * 100, line("new", output=8))
    counting = CountingReader()
    assert UsageReader(tmp_path, INDIA, counting).read(NOW).output_tokens_today == 8
    assert counting.bytes < 5 * 1024 * 1024


def test_sessions_that_are_active(tmp_path, transcript):
    write(
        transcript,
        line("a", session="one", at=NOW - timedelta(minutes=30))
        + line("b", session="two", at=NOW - timedelta(minutes=4))
        + line("c", session="two", at=NOW - timedelta(minutes=1)),
    )
    assert UsageReader(tmp_path, INDIA).read(NOW).active_sessions == 1


def test_a_folder_that_is_not_there(tmp_path):
    with pytest.raises(SourceError, match="none"):
        UsageReader(tmp_path / "none", INDIA).read(NOW)
