import json

import pytest

from flight_deck.projects import parse_projects, read_projects
from flight_deck.reading import SourceError

BASE = {"id": 9, "title": "T", "status": "started"}


def one(**fields):
    [project] = parse_projects(json.dumps([{**BASE, **fields}]))
    return project


@pytest.mark.parametrize("value", [0, 6, -1, 3.0, 2.5, "3", True, None, [3]])
def test_ratings_that_are_not_whole_numbers_from_1_to_5(value):
    project = one(feasibility=value, daily_use=value, cool=value, gpu_use=value)
    assert (project.feasibility, project.daily_use, project.cool, project.gpu_use) == (None,) * 4


def test_each_rating_goes_to_its_own_field():
    project = one(feasibility=1, daily_use=2, cool=3, gpu_use=5)
    assert (project.feasibility, project.daily_use, project.cool, project.gpu_use) == (1, 2, 3, 5)


@pytest.mark.parametrize(
    "fields",
    [
        {"id": True},
        {"id": "9"},
        {"id": 9.0},
        {"id": None},
        {"title": "  "},
        {"title": 5},
        {"title": None},
        {"status": None},
        {"status": 1},
    ],
)
def test_entries_that_are_left_out(fields):
    assert parse_projects(json.dumps([{**BASE, **fields}, BASE, None, [BASE]])) == (one(),)


def test_a_verdict_that_is_not_text():
    assert one(verdict=1).verdict is None
    assert one(verdict="small-version").verdict == "small-version"


def test_an_empty_list_and_a_null():
    assert parse_projects("[]") == ()
    with pytest.raises(SourceError):
        parse_projects("null")


def test_a_file_is_read_as_utf8(tmp_path):
    path = tmp_path / "p.json"
    path.write_bytes('[{"id": 1, "title": "घर", "status": "started"}]'.encode())
    assert read_projects(path)[0].title == "घर"
    path.write_bytes(b'[{"id": 1, "title": "\xff", "status": "started"}]')
    with pytest.raises(SourceError, match=r"p\.json"):
        read_projects(path)


def test_a_folder_instead_of_a_file(tmp_path):
    with pytest.raises(SourceError):
        read_projects(tmp_path)
