import pytest

from flight_deck.host import Host, parse_load, parse_memory, parse_uptime, read_host
from flight_deck.reading import SourceError

MEMORY = "MemTotal:       64908752 kB\nMemFree:          722916 kB\nMemAvailable:   54772048 kB\nBuffers:  470656 kB\n"
GIB = 1024**3


def write_proc(folder, uptime="22723.94 516212.48\n", load="2.09 2.51 2.52 3/1308 210851\n", memory=MEMORY):
    (folder / "uptime").write_text(uptime)
    (folder / "loadavg").write_text(load)
    (folder / "meminfo").write_text(memory)
    return folder


def test_uptime_is_rounded_down():
    assert parse_uptime("22723.94 516212.48\n") == 22723


def test_load_is_the_first_number():
    assert parse_load("2.09 2.51 2.52 3/1308 210851\n") == 2.09


def test_memory_in_use_leaves_out_what_could_be_freed():
    assert parse_memory(MEMORY) == (9899, 63387)


def test_a_missing_memory_line_is_named():
    with pytest.raises(SourceError, match="MemAvailable"):
        parse_memory("MemTotal: 100 kB\nMemFree: 50 kB\n")


@pytest.mark.parametrize("parse", [parse_uptime, parse_load])
def test_text_without_a_number_is_an_error(parse):
    with pytest.raises(SourceError):
        parse("")


def test_everything_together(tmp_path):
    host = read_host(
        write_proc(tmp_path),
        tmp_path,
        disk_usage=lambda _: (915 * GIB, 300 * GIB, 598 * GIB + GIB // 4),
        cores=24,
    )
    assert host == Host(22723, 2.09, 24, 9899, 63387, 598.2, 915.0)


def test_a_file_that_is_not_there(tmp_path):
    with pytest.raises(SourceError, match="uptime"):
        read_host(tmp_path, tmp_path, disk_usage=lambda _: (1, 1, 1), cores=1)
