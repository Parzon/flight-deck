import sqlite3
from datetime import UTC, date, datetime, timedelta

import pytest

from flight_deck.history import KEEP, History, HistoryError
from flight_deck.model_server import DayTotals

NOW = datetime(2026, 12, 29, 0, 30, tzinfo=UTC)
LOAD = "host.load_1m"
POWER = "gpu.power_watts"


@pytest.fixture
def path(tmp_path):
    return tmp_path / "data" / "history.sqlite3"


@pytest.fixture
def history(path):
    history = History(path)
    yield history
    history.close()


def values(history, metric=LOAD, minutes=1, now=NOW):
    return [value for _, value in history.points(metric, minutes, now)]


def test_points_are_evenly_spaced_and_end_now(history):
    points = history.points(LOAD, 1, NOW)
    assert points == [(NOW - timedelta(seconds=seconds), None) for seconds in (45, 30, 15, 0)]


def test_a_point_is_the_average_of_its_samples_and_none_where_there_are_none(history):
    for seconds, load in ((2, 4.0), (12, 2.0), (32, 1.5)):
        history.add(NOW - timedelta(seconds=seconds), {LOAD: load})
    assert values(history) == [None, 1.5, None, 3.0]


def test_long_times_have_at_most_240_points(history):
    history.add(NOW, {POWER: 298.5})
    points = history.points(POWER, 24 * 60, NOW)
    assert len(points) == 240
    assert points[1][0] - points[0][0] == timedelta(minutes=6)
    assert points[-1] == (NOW, 298.5)


def test_adding_a_sample_twice_changes_nothing(history):
    for load in (1.0, 5.0, 5.0):
        history.add(NOW, {LOAD: load, POWER: None})
    assert values(history)[-1] == 5.0
    assert values(history, POWER)[-1] is None


def test_unknown_metrics_and_numbers_of_minutes_are_refused(history):
    with pytest.raises(ValueError, match="gpu.colour"):
        history.add(NOW, {LOAD: 1.0, "gpu.colour": 3.0})
    assert values(history)[-1] is None
    with pytest.raises(ValueError, match="gpu.colour"):
        history.points("gpu.colour", 60, NOW)
    for minutes in (0, -5, 14 * 24 * 60 + 1):
        with pytest.raises(ValueError, match="minutes"):
            history.points(LOAD, minutes, NOW)


def test_samples_older_than_two_weeks_are_deleted(history, path):
    history.add(NOW - KEEP - timedelta(seconds=1), {LOAD: 1.0})
    history.add(NOW - KEEP, {LOAD: 2.0})
    history.add(NOW, {POWER: 100.0})
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT value FROM samples ORDER BY at_ms").fetchall() == [(2.0,), (100.0,)]


def test_everything_is_still_there_after_opening_again(path):
    totals = DayTotals(date(2026, 12, 29), 9726, 64, 26762, 22052)
    first = History(path)
    first.add(NOW, {LOAD: 2.5})
    first.save_totals(totals)
    first.close()
    second = History(path)
    assert values(second)[-1] == 2.5
    assert second.load_totals() == totals
    second.close()


def test_the_totals_of_the_latest_day_are_loaded(history):
    assert history.load_totals() is None
    history.save_totals(DayTotals(date(2026, 12, 29), 5, 6, 7, 8))
    history.save_totals(DayTotals(date(2026, 12, 29), 15, 16, 17, 18))
    history.save_totals(DayTotals(date(2026, 12, 28), 1, 2, 3, 4))
    assert history.load_totals() == DayTotals(date(2026, 12, 29), 15, 16, 17, 18)


def test_the_file_is_in_wal_mode_and_has_a_version(history, path):
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert connection.execute("PRAGMA user_version").fetchone() == (1,)


def test_a_damaged_file_is_set_aside(path):
    path.parent.mkdir()
    path.write_bytes(b"this is not a database, " * 100)
    history = History(path)
    history.add(NOW, {LOAD: 1.0})
    assert values(history)[-1] == 1.0
    history.close()
    assert path.with_name("history.sqlite3.damaged").read_bytes().startswith(b"this is not")


def test_a_file_from_a_newer_version_is_left_alone(path):
    History(path).close()
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 2")
    with pytest.raises(HistoryError):
        History(path)
    assert [file.name for file in path.parent.iterdir() if "damaged" in file.name] == []
