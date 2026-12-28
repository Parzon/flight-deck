import pytest

from flight_deck.host import parse_load, parse_memory, parse_uptime, read_host
from flight_deck.reading import SourceError

GIB = 1024**3


def test_whole_and_tiny_uptimes():
    assert parse_uptime("0.99 1.00") == 0
    assert parse_uptime("8640000 1") == 8640000
    assert isinstance(parse_uptime("5.5 1"), int)


def test_load_can_be_zero():
    assert parse_load("0.00 0.01 0.05 1/100 1") == 0.0


@pytest.mark.parametrize("text", ["", "   \n", "up 5 days"])
def test_no_number_at_the_start(text):
    for parse in (parse_uptime, parse_load):
        with pytest.raises(SourceError):
            parse(text)


def test_memory_lines_in_another_order_and_rounding_after_the_subtraction():
    text = "HugePages_Total:       0\nMemAvailable: 1023 kB\nSwapTotal: 9 kB\nMemTotal: 3072 kB\n"
    assert parse_memory(text) == (2, 3)
    assert parse_memory("MemTotal: 2047 kB\nMemAvailable: 1024 kB\n") == (0, 1)


@pytest.mark.parametrize(
    "text",
    ["MemAvailable: 5 kB\n", "MemTotal:\nMemAvailable: 5 kB\n", "MemTotal: lots kB\nMemAvailable: 5 kB\n"],
)
def test_a_total_that_cannot_be_used_is_named(text):
    with pytest.raises(SourceError, match="MemTotal"):
        parse_memory(text)


def write_proc(folder):
    folder.mkdir()
    (folder / "uptime").write_text("60.0 1.0")
    (folder / "loadavg").write_text("1.5 1 1 1/1 1")
    (folder / "meminfo").write_text("MemTotal: 4096 kB\nMemAvailable: 1024 kB")
    return folder


def test_the_disk_that_is_asked_and_its_rounding(tmp_path):
    asked = []

    def disk_usage(path):
        asked.append(path)
        return 100 * GIB + GIB // 3, 5, 14 * GIB + 9 * GIB // 10

    host = read_host(write_proc(tmp_path / "proc"), tmp_path / "data", disk_usage=disk_usage, cores=3)
    assert asked == [tmp_path / "data"]
    assert (host.disk_total_gib, host.disk_free_gib, host.cores) == (100.3, 14.9, 3)
    assert (host.memory_used_mib, host.memory_total_mib, host.uptime_seconds, host.load_1m) == (3, 4, 60, 1.5)


def test_a_disk_that_cannot_be_read(tmp_path):
    def disk_usage(path):
        raise FileNotFoundError(2, "No such file or directory", str(path))

    with pytest.raises(SourceError) as caught:
        read_host(write_proc(tmp_path / "proc"), tmp_path / "gone", disk_usage=disk_usage, cores=1)
    assert str(tmp_path / "gone") in str(caught.value)
    assert "No such file" in str(caught.value)


@pytest.mark.parametrize("name", ["loadavg", "meminfo"])
def test_each_absent_file_is_named(tmp_path, name):
    proc = write_proc(tmp_path / "proc")
    (proc / name).unlink()
    with pytest.raises(SourceError, match=name):
        read_host(proc, tmp_path, disk_usage=lambda _: (1, 1, 1), cores=1)
