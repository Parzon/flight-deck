"""The project list and its ratings, from the `projects.json` that the project folder generates."""

import json
from dataclasses import dataclass
from pathlib import Path

from flight_deck.reading import SourceError


@dataclass(frozen=True)
class Project:
    """One project idea. The four ratings go from 1 to 5; None when the file has no usable rating."""

    id: int
    title: str
    status: str
    verdict: str | None
    feasibility: int | None
    daily_use: int | None
    cool: int | None
    gpu_use: int | None


def parse_projects(text: str) -> tuple[Project, ...]:
    """Read a JSON list of projects such as

        [{"id": 1, "title": "Night Shift", "status": "running", "verdict": "build", "feasibility": 5,
          "daily_use": 4, "cool": 3, "gpu_use": 5, "difficulty": 2}]

    and keep the order of the file. Other keys are ignored. An entry is used only when it is an object with a
    whole-number `id`, a `title` that is not blank and a text `status`; other entries are left out, so that one
    bad entry does not hide the rest. A rating that is absent or not a whole number from 1 to 5 is None, and so
    is a `verdict` that is not text. JSON's true and false are not numbers.

    Raises SourceError when the text is not JSON or not a list.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise SourceError(f"projects is not JSON: {error}") from error
    if not isinstance(data, list):
        raise SourceError("projects is not a list")
    projects: list[Project] = []
    for entry in data:
        project = _parse_project(entry)
        if project is not None:
            projects.append(project)
    return tuple(projects)


def read_projects(path: Path) -> tuple[Project, ...]:
    """`parse_projects` of the file at `path`, read as UTF-8.

    Raises SourceError as `parse_projects` does, and with the path in the message when the file cannot be read
    or is not UTF-8.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise SourceError(f"{path} cannot be read: {error}") from error
    return parse_projects(text)


def _parse_project(entry: object) -> Project | None:
    if not isinstance(entry, dict):
        return None
    entry_id = entry.get("id")
    if isinstance(entry_id, bool) or not isinstance(entry_id, int):
        return None
    title = entry.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    status = entry.get("status")
    if not isinstance(status, str):
        return None
    verdict = entry.get("verdict")
    return Project(
        id=entry_id,
        title=title,
        status=status,
        verdict=verdict if isinstance(verdict, str) else None,
        feasibility=_rating(entry.get("feasibility")),
        daily_use=_rating(entry.get("daily_use")),
        cool=_rating(entry.get("cool")),
        gpu_use=_rating(entry.get("gpu_use")),
    )


def _rating(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if not 1 <= value <= 5:
        return None
    return value


def describe_projects(path: Path) -> str:
    """The projects for a model to read, one line each: number, title, verdict, status, its one-line pitch and file.

    Raises SourceError as `read_projects` does. The pitch and the file are left out when the list has none.
    """
    projects = read_projects(path)
    raw = {
        entry.get("id"): entry
        for entry in json.loads(path.read_text(encoding="utf-8"))
        if isinstance(entry, dict)
    }
    lines = []
    for project in projects:
        extra = [raw[project.id].get(key) for key in ("pitch", "file")]
        parts = [f"{project.id} {project.title}", project.verdict or "no verdict", project.status, *extra]
        lines.append(" | ".join(part for part in parts if isinstance(part, str)))
    return "\n".join(lines)
