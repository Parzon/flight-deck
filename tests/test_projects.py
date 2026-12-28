import json

import pytest

from flight_deck.projects import Project, parse_projects, read_projects
from flight_deck.reading import SourceError

FULL = {
    "id": 1,
    "title": "Night Shift",
    "status": "running",
    "verdict": "build",
    "feasibility": 5,
    "daily_use": 4,
    "cool": 3,
    "gpu_use": 1,
    "difficulty": 2,
    "needs": [],
}


def test_a_complete_project():
    assert parse_projects(json.dumps([FULL])) == (Project(1, "Night Shift", "running", "build", 5, 4, 3, 1),)


def test_a_project_without_ratings():
    [project] = parse_projects('[{"id": 4, "title": "घर की आँखें", "status": "not-started"}]')
    assert project == Project(4, "घर की आँखें", "not-started", None, None, None, None, None)


def test_the_order_of_the_file_is_kept():
    text = json.dumps([{**FULL, "id": number} for number in (3, 1, 2)])
    assert [project.id for project in parse_projects(text)] == [3, 1, 2]


def test_an_entry_that_cannot_be_used_does_not_hide_the_others():
    text = json.dumps([{"title": "no id", "status": "started"}, FULL, "a word"])
    assert [project.title for project in parse_projects(text)] == ["Night Shift"]


@pytest.mark.parametrize("text", ["", "[{", '{"projects": []}'])
def test_text_that_is_not_a_json_list(text):
    with pytest.raises(SourceError):
        parse_projects(text)


def test_a_file_that_is_not_there(tmp_path):
    with pytest.raises(SourceError, match=r"none\.json"):
        read_projects(tmp_path / "none.json")
