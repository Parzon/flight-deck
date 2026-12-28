import json
import os
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from flight_deck.claude_usage import (
    BLOCK_BYTES,
    UsageReader,
    find_start,
    line_time,
    parse_message,
    read_bytes,
)

NEW_YORK = ZoneInfo("America/New_York")
NOW = datetime(2026, 7, 4, 16, 0, tzinfo=UTC)  # noon in New York
MIDNIGHT = datetime(2026, 7, 4, 4, 0, tzinfo=UTC)


def line(message_id, at=NOW, session="s", output=1, fresh=0, written=0, cached=0, **more):
    usage = {
        "input_tokens": fresh,
        "cache_creation_input_tokens": written,
        "cache_read_input_tokens": cached,
        "output_tokens": output,
    }
    message = {"id": message_id, "usage": usage}
    entry = {
        "type": "assistant",
        "sessionId": session,
        "timestamp": at.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "message": message,
        **more,
    }
    return json.dumps(entry).encode() + b"\n"


class Watcher:
    def __init__(self):
        self.calls = []

    def __call__(self, path, offset, size):
        assert size <= BLOCK_BYTES
        block = read_bytes(path, offset, size)
        self.calls.append((path.name, offset, len(block)))
        return block

    @property
    def total(self):
        return sum(call[2] for call in self.calls)


def write(folder, name, *lines, changed_at=NOW):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(lines))
    os.utime(path, (changed_at.timestamp(), changed_at.timestamp()))
    return path


def append(path, *lines):
    with path.open("ab") as file:
        file.write(b"".join(lines))
    os.utime(path, (NOW.timestamp(), NOW.timestamp()))


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"\n",
        b"null\n",
        b"[1]\n",
        b"\xff\xfe\n",
        b'"assistant"\n',
        b'{"type": "assistant"}\n',
        b'{"type": "assistant", "timestamp": "2026-07-04T16:00:00.000Z", "message": "text"}\n',
        b'{"type": "assistant", "timestamp": "2026-07-04T16:00:00.000Z", "message": {"id": "m"}}\n',
        b'{"type": "assistant", "timestamp": "2026-07-04T16:00:00.000Z", "message": {"usage": {"output_tokens": 1}}}\n',
        b'{"type": "assistant", "timestamp": "yesterday", "message": {"id": "m", "usage": {}}}\n',
        b'{"type": "assistant", "timestamp": 5, "message": {"id": "m", "usage": {}}}\n',
        b'{"type": "user", "timestamp": "2026-07-04T16:00:00.000Z", "message": {"id": "m", "usage": {"output_tokens": 1}}}\n',
        b"[" * 100_000,
    ],
)
def test_lines_without_a_message_never_raise(content):
    assert parse_message(content) is None


def test_missing_and_null_counts_are_zero():
    message = parse_message(
        b'{"type": "assistant", "timestamp": "2026-07-04T16:00:00.500Z", "message": {"id": "m", "usage": {"output_tokens": null, "input_tokens": 3}}}'
    )
    assert (message.output_tokens, message.input_tokens, message.cache_read_tokens, message.session) == (
        0,
        3,
        0,
        "",
    )
    assert message.at == datetime(2026, 7, 4, 16, 0, 0, 500000, tzinfo=UTC)
    assert line_time(b'{"timestamp": "2026-07-04T18:00:00.000+02:00"}') in (
        NOW,
        None,
    )  # Claude Code always writes "Z"


def test_the_same_message_in_two_files_and_growing_counts(tmp_path):
    write(tmp_path, "p/a.jsonl", line("m", output=5, cached=70), line("m", output=9, cached=70))
    write(tmp_path, "p/a/subagents/agent-1.jsonl", line("m", output=7, cached=80), line("n", output=100))
    usage = UsageReader(tmp_path, NEW_YORK).read(NOW)
    assert (usage.output_tokens_today, usage.cache_read_tokens_today) == (109, 80)


def test_a_repeat_in_a_later_reading_counts_once(tmp_path):
    path = write(tmp_path, "a.jsonl", line("m", output=5))
    reader = UsageReader(tmp_path, NEW_YORK)
    reader.read(NOW)
    append(path, line("m", output=5), line("k", output=2))
    assert reader.read(NOW).output_tokens_today == 7


def test_a_file_last_changed_before_today_is_not_opened(tmp_path):
    write(tmp_path, "old.jsonl", line("m"), changed_at=MIDNIGHT - timedelta(seconds=1))
    write(tmp_path, "new.jsonl", line("n"), changed_at=MIDNIGHT + timedelta(seconds=1))
    write(tmp_path, "notes.txt", line("o"))
    watcher = Watcher()
    assert UsageReader(tmp_path, NEW_YORK, watcher).read(NOW).output_tokens_today == 1
    assert {call[0] for call in watcher.calls} == {"new.jsonl"}


def test_an_old_file_counts_once_it_changes(tmp_path):
    path = write(
        tmp_path, "old.jsonl", line("m", at=NOW - timedelta(days=2)), changed_at=NOW - timedelta(days=2)
    )
    reader = UsageReader(tmp_path, NEW_YORK)
    assert reader.read(NOW).output_tokens_today == 0
    append(path, line("n", output=4))
    assert reader.read(NOW).output_tokens_today == 4


def test_the_totals_start_again_on_the_next_local_day(tmp_path):
    path = write(tmp_path, "a.jsonl", line("m", output=50))
    reader = UsageReader(tmp_path, NEW_YORK)
    evening = datetime(2026, 7, 5, 3, 59, tzinfo=UTC)
    assert reader.read(evening).output_tokens_today == 50
    append(
        path, line("late", at=evening, output=3), line("early", at=evening + timedelta(minutes=2), output=8)
    )
    assert reader.read(evening + timedelta(minutes=3)).output_tokens_today == 8


def test_a_file_of_a_gigabyte_is_not_read_from_its_beginning(tmp_path):
    path = tmp_path / "huge.jsonl"
    with path.open("wb") as file:
        file.seek(1024**3)  # a hole: it takes no space on the disk
        file.write(b"\n" + line("old", at=MIDNIGHT - timedelta(hours=2), padding="x" * (2 * BLOCK_BYTES)))
        for number in range(3):
            file.write(
                line(f"old{number}", at=MIDNIGHT - timedelta(hours=1), padding="x" * (BLOCK_BYTES // 3))
            )
        for number in range(12):
            file.write(line(f"new{number}", padding="y" * (BLOCK_BYTES // 4)))
    os.utime(path, (NOW.timestamp(), NOW.timestamp()))
    watcher = Watcher()
    reader = UsageReader(tmp_path, NEW_YORK, watcher)
    assert reader.read(NOW).output_tokens_today == 12
    assert watcher.total < 14 * BLOCK_BYTES
    before = watcher.total
    reader.read(NOW)
    assert watcher.total == before


def test_an_old_line_among_todays_does_not_hide_what_is_before_it(tmp_path):
    big = {"padding": "x" * (BLOCK_BYTES // 2)}
    lines = [line("old1", at=MIDNIGHT - timedelta(days=1), **big) for _ in range(6)]
    lines += [
        line("first", output=10, at=MIDNIGHT + timedelta(minutes=1), **big),
        line("second", output=20, **big),
    ]
    lines += [
        line("replayed", at=MIDNIGHT - timedelta(hours=5)),
        line("third", output=30, **big),
        line("fourth", output=40),
    ]
    write(tmp_path, "a.jsonl", *lines)
    assert UsageReader(tmp_path, NEW_YORK).read(NOW).output_tokens_today == 100


def test_blocks_without_any_time_are_passed_over(tmp_path):
    silent = b'{"type": "snapshot", "data": "' + b"z" * (3 * BLOCK_BYTES) + b'"}\n'
    write(tmp_path, "a.jsonl", line("before", output=6), silent, line("after", output=7))
    assert UsageReader(tmp_path, NEW_YORK).read(NOW).output_tokens_today == 13


def test_where_reading_starts(tmp_path):
    old = line("o", at=MIDNIGHT - timedelta(hours=1), padding="x" * 1000)
    count = 5 * BLOCK_BYTES // len(old)
    path = write(tmp_path, "a.jsonl", old * count, line("n"))
    size = path.stat().st_size
    start = find_start(path, size, MIDNIGHT, read_bytes)
    assert size - 2 * BLOCK_BYTES <= start < size - BLOCK_BYTES
    assert start % len(old) == 0
    assert find_start(path, len(line("n")), MIDNIGHT, read_bytes) == 0
    small = write(tmp_path, "b.jsonl", line("n"), line("k"))
    assert find_start(small, small.stat().st_size, MIDNIGHT, read_bytes) == 0
    assert find_start(small, 0, MIDNIGHT, read_bytes) == 0


def test_a_line_longer_than_a_block_and_text_that_is_not_ascii(tmp_path):
    entry = line("m", output=11, padding="अ" * BLOCK_BYTES)
    write(tmp_path, "a.jsonl", line("k", output=1), entry, line("l", output=2))
    assert UsageReader(tmp_path, NEW_YORK).read(NOW).output_tokens_today == 14


def test_half_a_line_is_never_lost_however_it_grows(tmp_path):
    whole = line("m", output=11)
    path = write(tmp_path, "a.jsonl", line("k", output=1))
    reader = UsageReader(tmp_path, NEW_YORK)
    for piece in (whole[:10], whole[10:80], whole[80:-1]):
        append(path, piece)
        assert reader.read(NOW).output_tokens_today == 1
    append(path, whole[-1:])
    assert reader.read(NOW).output_tokens_today == 12


def test_a_broken_line_in_the_middle(tmp_path):
    write(
        tmp_path,
        "a.jsonl",
        line("k", output=1),
        line("x")[:50] + b"\n",
        b"\x00\x00\x00\n",
        line("l", output=2),
    )
    assert UsageReader(tmp_path, NEW_YORK).read(NOW).output_tokens_today == 3


def test_a_file_that_was_replaced_by_a_shorter_one(tmp_path):
    path = write(tmp_path, "a.jsonl", line("k", output=1), line("l", output=2))
    reader = UsageReader(tmp_path, NEW_YORK)
    reader.read(NOW)
    path.write_bytes(line("n", output=4))
    os.utime(path, (NOW.timestamp(), NOW.timestamp()))
    assert reader.read(NOW).output_tokens_today == 7


def test_a_file_that_disappears_while_it_is_read(tmp_path):
    write(tmp_path, "a.jsonl", line("a", output=1))
    gone = write(tmp_path, "b.jsonl", line("b", output=2))
    write(tmp_path, "c.jsonl", line("c", output=4))

    def read(path, offset, size):
        if path == gone:
            raise FileNotFoundError(2, "No such file", str(path))
        return read_bytes(path, offset, size)

    assert UsageReader(tmp_path, NEW_YORK, read).read(NOW).output_tokens_today == 5


def test_active_sessions_at_the_limit_and_sub_agents(tmp_path):
    write(
        tmp_path,
        "p/a.jsonl",
        line("a", session="one", at=NOW - timedelta(minutes=5)),
        line("b", session="two", at=NOW - timedelta(minutes=5, seconds=1)),
    )
    write(tmp_path, "p/one/subagents/x.jsonl", line("c", session="one", at=NOW - timedelta(minutes=1)))
    write(tmp_path, "q/c.jsonl", line("d", session="three", at=NOW))
    assert UsageReader(tmp_path, NEW_YORK).read(NOW).active_sessions == 2


def test_an_empty_folder(tmp_path):
    usage = UsageReader(tmp_path, NEW_YORK).read(NOW)
    assert (usage.output_tokens_today, usage.active_sessions) == (0, 0)
