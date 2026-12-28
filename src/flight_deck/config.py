"""Load and check `switchboard.toml`: what may be switched, and where things are.

The owner edits this file by hand, so a mistake must be found when it is loaded, all of them at once, each
with the place where it is. `switchboard.example.toml` shows every setting with its default value.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

UNIT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9@_.:-]{0,199}\.(service|timer)")
"""What a unit name must match in full. It cannot start with a dash, so it can never be read as an option."""

SWITCH_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
"""What a switch id must match in full. Ids appear in URLs."""

HOST_NAME = re.compile(r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]{1,5})?")
"""What an extra host must match in full, after lower-casing: a name, or a name and a port."""

DEFAULT_PORT = 9940
DEFAULT_MODEL_URL = "http://127.0.0.1:9931"
DEFAULT_PATHS: dict[str, str] = {
    "panel": "web",
    "history": "~/.local/share/flight-deck/history.sqlite3",
    "ideas": "/opt/killer-projects/ideas",
    "projects": "/opt/killer-projects/projects.json",
    "briefings": "~/projects/briefing/outbox",
    "queues": "~/local-ai/queues",
    "transcripts": "~/.claude/projects",
    "gpu_mode": "~/local-ai/run/gpu-mode",
    "active_model": "~/local-ai/run/active-model",
    "model_profiles": "/opt/local-ai/config/models",
    "disk": "/",
}


class ConfigError(ValueError):
    """The switchboard cannot be used. `problems` holds one text per mistake; str() joins them by lines."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Switch:
    """One systemd user unit that the panel may switch. `guarded` ones need a second confirmation."""

    id: str
    unit: str
    title: str
    purpose: str
    group: str
    guarded: bool = False


@dataclass(frozen=True)
class Paths:
    """Where everything is. All absolute."""

    panel: Path
    history: Path
    ideas: Path
    projects: Path
    briefings: Path
    queues: Path
    transcripts: Path
    gpu_mode: Path
    active_model: Path
    model_profiles: Path
    disk: Path


@dataclass(frozen=True)
class Config:
    """A checked switchboard. `switches` keep the order of the file."""

    port: int
    time_zone: ZoneInfo
    extra_hosts: tuple[str, ...]
    model_url: str
    paths: Paths
    switches: tuple[Switch, ...]


def parse_config(text: str, *, home: Path, folder: Path) -> Config:
    """Check the text of a switchboard file and return it with defaults filled in.

    The file has three optional parts: a [deck] table, a [paths] table, and any number of [[switch]] tables.
    An empty text is valid: all defaults and no switches.

    [deck]
      port         a whole number from 1024 to 65535; default DEFAULT_PORT
      time_zone    a name from the time zone database, such as "Asia/Kolkata"; default "UTC"
      extra_hosts  a list of names that match HOST_NAME once lower-cased; stored lower-cased; default empty
      model_url    must start with "http://"; stored without slashes at its end; default DEFAULT_MODEL_URL
    [paths]
      the keys of DEFAULT_PATHS, each a non-empty string. "~" alone or "~/..." starts at `home`; any other
      relative path starts at `folder` (the folder that holds the file).
    [[switch]]
      id, unit, title, purpose, group   required, strings that are not blank
      guarded                           true or false; default false
      id must match SWITCH_ID and unit must match UNIT_NAME, both in full. No two switches may have the
      same id, and no two the same unit.

    TOML's true and false are never accepted as numbers.

    Raises ConfigError with ALL problems, not only the first. Each starts with the place, then ": ":
      - text that is not TOML: one problem, "switchboard: not valid TOML: <the parser's message>"
      - a key that is not listed above: "<place>: unknown key"
      - a required key that is absent: "<place>: missing"
      - a value that breaks a rule: "<place>: " and what it must be, in your own words
      - a repeated id or unit, reported for the later one: "<place>: already used by an earlier switch"
    Places are "deck.port", "paths.ideas", "switch[0].unit" (counted from 0), "deck" when a part is not the
    right kind of table, or the bare name of an unknown top-level key. The order of problems is free.
    """
    raise NotImplementedError


def load_config(path: Path, *, home: Path) -> Config:
    """Read `path` as UTF-8 and return `parse_config` of it, with `folder` the absolute folder of `path`.

    Raises ConfigError as `parse_config` does, and with one problem that starts with the path when the file
    cannot be read or is not UTF-8.
    """
    raise NotImplementedError
