import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from flight_deck.reading import iso_time, missing, taken, to_json

AT = datetime(2026, 12, 29, 0, 30, 0, 987654, tzinfo=UTC)


@dataclass(frozen=True)
class Tyre:
    name: str
    pressure_bar: float | None
    fitted_at: datetime


def test_a_reading_that_worked_has_a_value_and_no_reason():
    assert to_json(taken(7, AT)) == {"ok": True, "at": "2026-12-29T00:30:00Z", "value": 7}


def test_a_reading_that_failed_has_a_reason_and_no_value():
    assert to_json(missing("the sensor is off", AT)) == {
        "ok": False,
        "at": "2026-12-29T00:30:00Z",
        "why": "the sensor is off",
    }


def test_dataclasses_dates_and_tuples_become_plain_json():
    value = {"tyres": (Tyre("front", 2.4, AT), Tyre("रियर", None, AT)), "day": date(2026, 12, 29)}
    assert json.loads(json.dumps(to_json(value))) == {
        "tyres": [
            {"name": "front", "pressure_bar": 2.4, "fitted_at": "2026-12-29T00:30:00Z"},
            {"name": "रियर", "pressure_bar": None, "fitted_at": "2026-12-29T00:30:00Z"},
        ],
        "day": "2026-12-29",
    }


def test_times_are_converted_to_utc():
    india = timezone(timedelta(hours=5, minutes=30))
    assert iso_time(datetime(2026, 12, 29, 6, 0, tzinfo=india)) == "2026-12-29T00:30:00Z"


def test_a_time_without_a_zone_is_refused():
    with pytest.raises(ValueError, match="time zone"):
        iso_time(datetime(2026, 12, 29))  # noqa: DTZ001


def test_an_unknown_type_is_refused():
    with pytest.raises(TypeError, match="set"):
        to_json({"names": {"a", "b"}})
