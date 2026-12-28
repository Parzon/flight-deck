import json
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from flight_deck.model_server import (
    MOST_TRIES,
    TIMEOUT_SECONDS,
    DayTotals,
    ModelReader,
    SlotWork,
    add_finished,
    busy_slots,
    growth,
    parse_metrics,
)
from flight_deck.reading import SourceError

URL = "http://localhost:8001"
NOW = datetime(2026, 6, 10, 21, 59, tzinfo=UTC)  # 23:59 in Berlin
DAY = date(2026, 6, 10)


def slot(task, output, prompt=0, working=True):
    return {
        "is_processing": working,
        "id_task": task,
        "n_prompt_tokens_processed": prompt,
        "next_token": [{"n_decoded": output}],
    }


def page(output, prompt=0, waiting=None):
    lines = [f"llamacpp:tokens_predicted_total {output}", f"llamacpp:prompt_tokens_total {prompt}"]
    return "\n".join(lines + ([f"llamacpp:requests_deferred {waiting}"] if waiting is not None else []))


class Server:
    """Answers /metrics and /slots from lists; the last entry of a list repeats for ever."""

    def __init__(self, metrics, slots, models='{"data": [{"id": "m"}]}'):
        self.pages = {
            "/v1/models": [models],
            "/metrics": list(metrics),
            "/slots": [entry if isinstance(entry, str) else json.dumps(entry) for entry in slots],
        }
        self.calls = []

    def __call__(self, url, timeout_seconds):
        assert timeout_seconds == TIMEOUT_SECONDS
        path = url.removeprefix(URL)
        self.calls.append(path)
        pages = self.pages[path]
        entry = pages.pop(0) if len(pages) > 1 else pages[0]
        if isinstance(entry, Exception):
            raise entry
        return entry


def reader(server, tmp_path, saved=None):
    return ModelReader(
        server,
        URL,
        ZoneInfo("Europe/Berlin"),
        saved=saved,
        mode=lambda: "code",
        active_model=tmp_path / "active",
        profiles=tmp_path / "profiles",
    )


def test_metrics_lines_that_are_left_out():
    text = '\n#x 1\na 1\nb{reason="x y"} 2\nc\nd NaNo\ne 2.5e+03\n  \n'
    assert parse_metrics(text) == {"a": 1.0, "e": 2500.0}


def test_slots_with_missing_fields():
    slots = [
        {"is_processing": True, "id_task": 3},
        {"is_processing": True, "id_task": 4, "next_token": []},
        slot(5, 9, working=False),
    ]
    assert busy_slots(slots) == (SlotWork(3, 0, 0), SlotWork(4, 0, 0))


def test_adding_the_same_counters_again_changes_nothing():
    totals = DayTotals(DAY, 5, 6, 700, 800)
    assert add_finished(totals, 700, 800, DAY) == totals


@pytest.mark.parametrize(("output", "prompt", "expected"), [(3, 900, (13, 920)), (600, 4, (610, 24))])
def test_one_lower_counter_is_enough_to_see_a_restart(output, prompt, expected):
    totals = add_finished(DayTotals(DAY, 10, 20, 500, 800), output, prompt, DAY)
    assert (totals.output_tokens, totals.prompt_tokens) == expected
    assert (totals.output_counter, totals.prompt_counter) == (output, prompt)


def test_a_restart_and_a_new_day_together():
    totals = add_finished(DayTotals(DAY, 10, 20, 500, 800), 7, 9, date(2026, 6, 11))
    assert totals == DayTotals(date(2026, 6, 11), 7, 9, 7, 9)


def test_growth_is_never_negative_and_ignores_requests_that_ended():
    assert growth([SlotWork(1, 9, 90), SlotWork(2, 1, 5000)], [SlotWork(1, 3, 80)]) == (0, 0)
    assert growth([], [SlotWork(1, 3, 8), SlotWork(2, 4, 9)]) == (17, 7)
    assert growth([SlotWork(1, 3, 8)], []) == (0, 0)


def test_speed_with_several_requests(tmp_path):
    server = Server([page(0)], [[slot(1, 100, 50), slot(2, 10, 5)], [slot(3, 12, 400), slot(1, 130, 50)]])
    model = reader(server, tmp_path)
    model.read(NOW)
    value = model.read(NOW + timedelta(seconds=4))
    assert (value.output_tokens_per_second, value.prompt_tokens_per_second) == (10.5, 100.0)


def test_the_request_that_replaces_another_in_the_same_slot_is_new(tmp_path):
    server = Server([page(500), page(500), page(1500), page(1500)], [[slot(1, 1000)], [slot(2, 30)]])
    model = reader(server, tmp_path)
    assert model.read(NOW).output_tokens_today == 1000
    value = model.read(NOW + timedelta(seconds=10))
    assert (value.output_tokens_per_second, value.output_tokens_today) == (3.0, 1030)


@pytest.mark.parametrize(("seconds", "rate"), [(60, 0.5), (61, None), (0, None), (-5, None)])
def test_samples_that_can_be_compared(tmp_path, seconds, rate):
    server = Server([page(0)], [[slot(1, 100)], [slot(1, 130)]])
    model = reader(server, tmp_path)
    model.read(NOW)
    assert model.read(NOW + timedelta(seconds=seconds)).output_tokens_per_second == rate


def test_an_idle_server_has_speed_zero_from_the_first_sample(tmp_path):
    value = reader(Server([page(9, 9)], [[slot(1, 50, working=False)]]), tmp_path).read(NOW)
    assert (value.output_tokens_per_second, value.prompt_tokens_per_second) == (0, 0)
    assert (value.output_tokens_today, value.waiting, value.profile, value.profiles) == (0, 0, None, ())


def test_a_reply_that_ends_between_two_requests_is_not_counted_twice(tmp_path):
    # the slots still show the reply, the counter already has it: the sample is taken again
    server = Server([page(100), page(600), page(600)], [[slot(1, 500)], [slot(1, 0, working=False)]])
    value = reader(server, tmp_path, saved=DayTotals(DAY, 0, 0, 100, 0)).read(NOW)
    assert value.output_tokens_today == 500
    assert server.calls == ["/v1/models", "/metrics", "/slots", "/metrics", "/slots", "/metrics"]


def test_a_quiet_sample_needs_four_requests(tmp_path):
    server = Server([page(100)], [[slot(1, 5)]])
    reader(server, tmp_path).read(NOW)
    assert server.calls == ["/v1/models", "/metrics", "/slots", "/metrics"]


def test_a_very_busy_server_does_not_hold_the_reader_for_ever(tmp_path):
    server = Server([page(number) for number in range(1, 40)], [[]])
    model = reader(server, tmp_path, saved=DayTotals(DAY, 0, 0, 0, 0))
    assert model.read(NOW).output_tokens_today == MOST_TRIES + 1
    assert server.calls.count("/slots") == MOST_TRIES


def test_the_day_changes_at_local_midnight(tmp_path):
    server = Server([page(100, 10), page(100, 10), page(150, 30)], [[]])
    model = reader(server, tmp_path, saved=DayTotals(DAY, 1000, 100, 100, 10))
    assert model.read(NOW).output_tokens_today == 1000
    value = model.read(NOW + timedelta(minutes=2))
    assert (value.output_tokens_today, value.prompt_tokens_today) == (50, 20)
    assert model.totals.day == date(2026, 6, 11)


def test_tokens_in_progress_are_not_saved_as_finished(tmp_path):
    model = reader(Server([page(100, 10)], [[slot(1, 77, 5)]]), tmp_path, saved=DayTotals(DAY, 1, 2, 100, 10))
    value = model.read(NOW)
    assert (value.output_tokens_today, value.prompt_tokens_today) == (78, 2)
    assert model.totals == DayTotals(DAY, 1, 2, 100, 10)


@pytest.mark.parametrize(
    ("metrics", "slots", "models"),
    [
        ("llamacpp:prompt_tokens_total 5", [], '{"data": [{"id": "m"}]}'),
        ("llamacpp:tokens_predicted_total 5", [], '{"data": [{"id": "m"}]}'),
        (page(5), "Loading model", '{"data": [{"id": "m"}]}'),
        (page(5), {"error": "off"}, '{"data": [{"id": "m"}]}'),
        (page(5), [1, 2], '{"data": [{"id": "m"}]}'),
        (page(5), [], '{"data": []}'),
        (page(5), [], "[]"),
        (page(5), [], "<html>"),
        (page(5), [], SourceError("no")),
    ],
)
def test_answers_that_are_not_what_they_should_be_change_nothing(tmp_path, metrics, slots, models):
    saved = DayTotals(DAY, 1, 2, 3, 4)
    model = reader(Server([metrics], [slots], models), tmp_path, saved=saved)
    with pytest.raises(SourceError):
        model.read(NOW)
    assert model.totals == saved


def test_a_failed_reading_keeps_the_sample_to_compare_with(tmp_path):
    server = Server([page(0)], [[slot(1, 100)], "oops", [slot(1, 160)]])
    model = reader(server, tmp_path)
    model.read(NOW)
    with pytest.raises(SourceError):
        model.read(NOW + timedelta(seconds=2))
    assert model.read(NOW + timedelta(seconds=4)).output_tokens_per_second == 15.0


def test_a_blank_profile_file_is_no_profile(tmp_path):
    (tmp_path / "active").write_text(" \n")
    assert reader(Server([page(0, 0, 3)], [[]]), tmp_path).read(NOW).profile is None
