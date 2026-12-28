import json
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from flight_deck.model_server import (
    DayTotals,
    ModelReader,
    SlotWork,
    add_finished,
    busy_slots,
    growth,
    parse_metrics,
)
from flight_deck.reading import SourceError

NOW = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)
TODAY = date(2026, 12, 29)
METRICS = """# HELP llamacpp:prompt_tokens_total Number of prompt tokens processed, excluding cached tokens
# TYPE llamacpp:prompt_tokens_total counter
llamacpp:prompt_tokens_total {prompt}
# TYPE llamacpp:tokens_predicted_total counter
llamacpp:tokens_predicted_total {output}
# TYPE llamacpp:requests_deferred gauge
llamacpp:requests_deferred 2
llamacpp:prompt_cache_disk_skips_total{{reason="quota"}} 0
"""
IDLE = {"id": 1, "n_ctx": 131072, "is_processing": False}


def busy(task, prompt, output):
    token = {"has_next_token": True, "n_remain": 500, "n_decoded": output}
    return {
        "id": 0,
        "is_processing": True,
        "id_task": task,
        "n_prompt_tokens_processed": prompt,
        "next_token": [token],
    }


class Server:
    """Plays the model server. Tests change its numbers between two readings."""

    def __init__(self, output=1000, prompt=500, slots=(IDLE,)):
        self.output, self.prompt, self.slots = output, prompt, slots
        self.fetched = []

    def __call__(self, url, timeout_seconds):
        self.fetched.append(url)
        path = url.removeprefix("http://127.0.0.1:9931")
        return {
            "/v1/models": json.dumps({"object": "list", "data": [{"id": "glimmer"}]}),
            "/slots": json.dumps(list(self.slots)),
            "/metrics": METRICS.format(output=self.output, prompt=self.prompt),
        }[path]


def reader(server, tmp_path, saved=None, mode="code"):
    return ModelReader(
        server,
        "http://127.0.0.1:9931",
        ZoneInfo("Asia/Kolkata"),
        saved=saved,
        mode=lambda: mode,
        active_model=tmp_path / "active-model",
        profiles=tmp_path / "models",
    )


def test_metrics_are_read_by_name():
    values = parse_metrics(METRICS.format(output="1.23457e+06", prompt=21988))
    assert values == {
        "llamacpp:prompt_tokens_total": 21988,
        "llamacpp:tokens_predicted_total": 1234570,
        "llamacpp:requests_deferred": 2,
    }


def test_only_working_slots_count():
    assert busy_slots([IDLE, busy(17080, 173, 2840)]) == (
        SlotWork(task=17080, prompt_tokens=173, output_tokens=2840),
    )


def test_totals_grow_by_the_difference():
    first = add_finished(None, 17036, 21988, TODAY)
    assert first == DayTotals(TODAY, 0, 0, 17036, 21988)
    assert add_finished(first, 26762, 22052, TODAY) == DayTotals(TODAY, 9726, 64, 26762, 22052)


def test_totals_survive_a_restart_of_the_server():
    before = DayTotals(TODAY, 9726, 64, 26762, 22052)
    assert add_finished(before, 300, 40, TODAY) == DayTotals(TODAY, 10026, 104, 300, 40)


def test_a_new_day_starts_at_zero():
    before = DayTotals(date(2026, 12, 28), 9726, 64, 26762, 22052)
    assert add_finished(before, 26800, 22060, TODAY) == DayTotals(TODAY, 38, 8, 26800, 22060)


def test_growth_follows_the_request_and_not_the_slot():
    before = [SlotWork(1, 100, 50), SlotWork(2, 10, 900)]
    now = [SlotWork(3, 20, 5), SlotWork(1, 100, 80)]
    assert growth(before, now) == (35, 20)


def test_speed_comes_from_the_slots_while_the_counters_stand_still(tmp_path):
    server = Server(slots=[busy(7, 173, 2840), IDLE])
    model = reader(server, tmp_path)
    first = model.read(NOW)
    assert (first.slots_busy, first.slots_total, first.waiting, first.id) == (1, 2, 2, "glimmer")
    assert (first.output_tokens_per_second, first.prompt_tokens_per_second) == (None, None)
    server.slots = [busy(7, 173, 2870), IDLE]
    second = model.read(NOW + timedelta(seconds=2))
    assert (second.output_tokens_per_second, second.prompt_tokens_per_second) == (15.0, 0.0)
    assert second.output_tokens_today == 2870


def test_a_reply_counts_once_when_it_ends(tmp_path):
    server = Server(output=1000, slots=[busy(7, 173, 400)])
    model = reader(server, tmp_path)
    assert model.read(NOW).output_tokens_today == 400
    server.output, server.slots = 1410, [IDLE]
    ended = model.read(NOW + timedelta(seconds=2))
    assert (ended.output_tokens_today, ended.output_tokens_per_second) == (410, 0.0)


def test_saved_totals_continue(tmp_path):
    model = reader(Server(output=1000, prompt=500), tmp_path, saved=DayTotals(TODAY, 70, 7, 900, 450))
    value = model.read(NOW)
    assert (value.output_tokens_today, value.prompt_tokens_today) == (170, 57)
    assert model.totals == DayTotals(TODAY, 170, 57, 1000, 500)


def test_the_profile_and_the_profiles(tmp_path):
    (tmp_path / "active-model").write_text("glimmer\n")
    (tmp_path / "models").mkdir()
    for name in ("qwen4.env", "glimmer.env", "notes.txt"):
        (tmp_path / "models" / name).touch()
    value = reader(Server(), tmp_path).read(NOW)
    assert (value.profile, value.profiles) == ("glimmer", ("glimmer", "qwen4"))


def test_in_media_mode_nothing_is_fetched(tmp_path):
    server = Server()
    with pytest.raises(SourceError, match="media mode"):
        reader(server, tmp_path, mode="media").read(NOW)
    assert server.fetched == []
