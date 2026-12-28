"""The project list and its ratings, from the `projects.json` that the project folder generates."""

from dataclasses import dataclass
from pathlib import Path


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
    raise NotImplementedError


def read_projects(path: Path) -> tuple[Project, ...]:
    """`parse_projects` of the file at `path`, read as UTF-8.

    Raises SourceError as `parse_projects` does, and with the path in the message when the file cannot be read
    or is not UTF-8.
    """
    raise NotImplementedError
