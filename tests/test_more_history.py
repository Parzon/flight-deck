import math
import sqlite3
import threading
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from flight_deck.history import KEEP, METRICS, SCHEMA, History, HistoryError
from flight_deck.model_server import DayTotals

NOW = datetime(2026, 3, 5, 12, 0, 0, 500000, tzinfo=UTC)
TEMPERATURE = "gpu.temperature_c"
SPEED = "model.output_tokens_per_second"


@pytest.fixture
def path(tmp_path):
    return tmp_path / "h.db"


@pytest.fixture
def history(path):
    history = History(path)
    yield history
    history.close()


def ago(**length):
    return NOW - timedelta(**length)


def rows(path):
    with sqlite3.connect(path) as connection:
        return connection.execute(
            "SELECT metric, at_ms, value FROM samples ORDER BY metric, at_ms"
        ).fetchall()


@pytest.mark.parametrize(
    ("minutes", "count", "seconds"),
    [(1, 4, 15), (59, 236, 15), (60, 240, 15), (61, 240, 15.25), (20160, 240, 5040)],
)
def test_how_many_points_and_how_far_apart(history, minutes, count, seconds):
    points = history.points(TEMPERATURE, minutes, NOW)
    assert len(points) == count
    assert {later[0] - earlier[0] for earlier, later in zip(points, points[1:], strict=False)} == {
        timedelta(seconds=seconds)
    }
    assert points[-1][0] == NOW


def test_a_sample_exactly_on_a_border_belongs_to_the_earlier_point(history):
    history.add(ago(seconds=60), {SPEED: 100.0})  # just outside
    history.add(ago(seconds=59, milliseconds=999), {SPEED: 1.0})
    history.add(ago(seconds=45), {SPEED: 3.0})
    history.add(ago(seconds=15), {SPEED: 7.0})
    history.add(NOW, {SPEED: 9.0})
    history.add(NOW + timedelta(milliseconds=1), {SPEED: 100.0})
    assert [value for _, value in history.points(SPEED, 1, NOW)] == [2.0, None, 7.0, 9.0]


def test_zero_is_a_value_and_not_a_gap(history):
    history.add(NOW, {SPEED: 0.0, TEMPERATURE: 0})
    assert history.points(SPEED, 1, NOW)[-1][1] == 0.0
    assert history.points(TEMPERATURE, 1, NOW)[-1][1] == 0.0


def test_times_in_another_zone_and_answers_in_utc(history):
    tokyo = timezone(timedelta(hours=9))
    history.add(NOW.astimezone(tokyo), {SPEED: 4.0})
    points = history.points(SPEED, 1, NOW.astimezone(tokyo))
    assert points[-1] == (NOW, 4.0)
    assert points[-1][0].utcoffset() == timedelta(0)


def test_metrics_do_not_mix(history):
    history.add(NOW, {metric: float(number) for number, metric in enumerate(METRICS)})
    assert [history.points(metric, 5, NOW)[-1][1] for metric in METRICS] == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]


@pytest.mark.parametrize("value", [None, math.nan, math.inf, -math.inf])
def test_what_is_not_a_measurement_is_not_stored(history, path, value):
    history.add(NOW, {SPEED: value, TEMPERATURE: 50})
    assert [row[0] for row in rows(path)] == [TEMPERATURE]


def test_an_empty_sample_is_fine_and_still_deletes_old_ones(history, path):
    history.add(NOW - KEEP - timedelta(milliseconds=1), {SPEED: 1.0})
    history.add(NOW, {})
    assert rows(path) == []


def test_a_sample_is_stored_completely_or_not_at_all(history, path):
    old = NOW - KEEP - timedelta(days=1)
    history.add(old, {SPEED: 1.0})

    trap = sqlite3.connect(path)
    trap.execute(
        "CREATE TRIGGER cut BEFORE INSERT ON samples WHEN NEW.value = 13 BEGIN SELECT RAISE(ABORT, 'cut'); END"
    )
    trap.commit()
    trap.close()
    with pytest.raises(sqlite3.Error):
        history.add(NOW, {TEMPERATURE: 60.0, SPEED: 13.0})
    assert [(row[0], row[2]) for row in rows(path)] == [(SPEED, 1.0)]
    history.add(NOW, {TEMPERATURE: 61.0})
    assert [(row[0], row[2]) for row in rows(path)] == [(TEMPERATURE, 61.0)]


def test_an_unknown_name_changes_nothing_even_after_a_known_one(history, path):
    with pytest.raises(ValueError):
        history.add(NOW, {SPEED: 1.0, "host.load_5m": 1.0})
    assert rows(path) == []


def test_many_threads_write_and_read(history, path):
    errors = []

    def work(number):
        try:
            for step in range(25):
                history.add(NOW + timedelta(milliseconds=number * 1000 + step), {SPEED: 1.0})
                history.points(SPEED, 60, NOW)
                history.save_totals(DayTotals(date(2026, 3, number + 1), step, 0, 0, 0))
        except Exception as error:  # the test reports it below
            errors.append(error)

    threads = [threading.Thread(target=work, args=(number,)) for number in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert len(rows(path)) == 150
    assert history.load_totals() == DayTotals(date(2026, 3, 6), 24, 0, 0, 0)


def test_two_programs_can_use_the_file(history, path):
    other = History(path)
    other.add(NOW, {SPEED: 2.0})
    history.add(NOW, {TEMPERATURE: 3.0})
    assert history.points(SPEED, 1, NOW)[-1][1] == 2.0
    other.close()


def test_a_locked_file_is_not_a_damaged_one(path, monkeypatch):
    History(path).close()
    real = sqlite3.connect

    def impatient(database, timeout=5.0, *args, **kwargs):
        return real(database, 0.05, *args, **kwargs)

    holder = real(path, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    holder.execute("INSERT INTO token_days VALUES ('2026-03-05', 1, 2, 3, 4)")
    monkeypatch.setattr(sqlite3, "connect", impatient)
    try:
        History(path).close()
    except (sqlite3.Error, HistoryError, OSError):
        pass  # how it says so is its own choice
    holder.execute("COMMIT")
    holder.close()
    assert not path.with_name("h.db.damaged").exists()
    history = History(path)
    assert history.load_totals() == DayTotals(date(2026, 3, 5), 1, 2, 3, 4)
    history.close()


def test_a_damaged_file_takes_its_side_files_with_it_and_replaces_an_older_one(path):
    History(path).close()
    path.write_bytes(b"second" * 200)
    path.with_name("h.db.damaged").write_bytes(b"first")
    path.with_name("h.db-wal").write_bytes(b"left over")
    path.with_name("h.db-shm").write_bytes(b"left over")
    history = History(path)
    history.add(NOW, {SPEED: 1.0})
    assert history.load_totals() is None
    history.close()
    assert path.with_name("h.db.damaged").read_bytes().startswith(b"second")
    assert not path.with_name("h.db-wal").exists()
    again = History(path)
    assert again.points(SPEED, 1, NOW)[-1][1] == 1.0
    again.close()


def test_a_newer_file_is_not_changed(path):
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE future (x)")
        connection.execute("INSERT INTO future VALUES (42)")
        connection.execute("PRAGMA user_version = 7")
    connection.close()
    with pytest.raises(HistoryError):
        History(path)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT x FROM future").fetchone() == (42,)
        names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    connection.close()
    assert names == {"future"}


def test_a_new_file_that_was_cut_while_it_was_made(path, monkeypatch):
    broken = (SCHEMA[0], "CREATE TABLE oops (")
    monkeypatch.setattr("flight_deck.history.SCHEMA", broken)
    with pytest.raises((sqlite3.Error, HistoryError)):
        History(path)
    monkeypatch.undo()
    history = History(path)
    history.add(NOW, {SPEED: 1.0})
    history.save_totals(DayTotals(date(2026, 3, 5), 1, 2, 3, 4))
    history.close()
