"""Load and check `switchboard.toml`: what may be switched, and where things are.

The owner edits this file by hand, so a mistake must be found when it is loaded, all of them at once, each
with the place where it is. `switchboard.example.toml` shows every setting with its default value.
"""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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
    "talks": "~/.local/share/flight-deck/talks",
}


class ConfigError(ValueError):
    """The switchboard cannot be used. `problems` holds one text per mistake; str() joins them by lines."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Switch:
    """One systemd user unit that the panel may switch. `guarded` ones need a second confirmation.

    `consequence` says what the owner loses, for units that could lock the owner out. Such a unit is guarded, and
    switching it off needs a third yes, given after this text was shown.
    """

    id: str
    unit: str
    title: str
    purpose: str
    group: str
    guarded: bool = False
    consequence: str = ""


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
    talks: Path = Path("talks")


@dataclass(frozen=True)
class Config:
    """A checked switchboard. `switches` keep the order of the file.

    `orchestrator` is the program that answers the owner (see `outside.make_ask`) and `recorder` the one that says what
    last happened, both as argument lists; empty means that there is none.
    """

    port: int
    time_zone: ZoneInfo
    extra_hosts: tuple[str, ...]
    model_url: str
    paths: Paths
    switches: tuple[Switch, ...]
    orchestrator: tuple[str, ...] = ()
    recorder: tuple[str, ...] = ()


_DECK_KEYS: frozenset[str] = frozenset({"port", "time_zone", "extra_hosts", "model_url"})
_SWITCH_KEYS: frozenset[str] = frozenset(
    {"id", "unit", "title", "purpose", "group", "guarded", "consequence"}
)


def _port(value: object, problems: list[str]) -> int:
    if type(value) is not int or not 1024 <= value <= 65535:
        problems.append("deck.port: must be a whole number from 1024 to 65535")
        return DEFAULT_PORT
    return value


def _time_zone(value: object, problems: list[str]) -> ZoneInfo:
    if not isinstance(value, str):
        problems.append("deck.time_zone: must be a time zone name")
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError) as error:
        problems.append(f"deck.time_zone: unknown time zone: {error}")
        return ZoneInfo("UTC")


def _extra_hosts(value: object, problems: list[str]) -> tuple[str, ...]:
    if not isinstance(value, list):
        problems.append("deck.extra_hosts: must be a list of host names")
        return ()
    hosts: list[str] = []
    for entry in value:
        if isinstance(entry, str) and HOST_NAME.fullmatch(entry.lower()):
            hosts.append(entry.lower())
        else:
            problems.append("deck.extra_hosts: must be a host name")
    return tuple(hosts)


def _model_url(value: object, problems: list[str]) -> str:
    if not isinstance(value, str) or not value.startswith("http://"):
        problems.append('deck.model_url: must start with "http://"')
        return DEFAULT_MODEL_URL
    return value.rstrip("/")


def _deck(raw: object, problems: list[str]) -> tuple[int, ZoneInfo, tuple[str, ...], str]:
    if not isinstance(raw, dict):
        problems.append("deck: must be a table")
        return DEFAULT_PORT, ZoneInfo("UTC"), (), DEFAULT_MODEL_URL
    for key in raw:
        if key not in _DECK_KEYS:
            problems.append(f"deck.{key}: unknown key")
    port = _port(raw["port"], problems) if "port" in raw else DEFAULT_PORT
    time_zone = _time_zone(raw["time_zone"], problems) if "time_zone" in raw else ZoneInfo("UTC")
    extra_hosts = _extra_hosts(raw["extra_hosts"], problems) if "extra_hosts" in raw else ()
    model_url = _model_url(raw["model_url"], problems) if "model_url" in raw else DEFAULT_MODEL_URL
    return port, time_zone, extra_hosts, model_url


def _resolve_path(value: str, *, home: Path, folder: Path) -> Path:
    if value == "~":
        return home
    if value.startswith("~/"):
        return home / value[2:]
    path = Path(value)
    return path if path.is_absolute() else folder / path


def _parse_paths(raw: object, problems: list[str], *, home: Path, folder: Path) -> Paths:
    values: dict[str, str] = dict(DEFAULT_PATHS)
    if not isinstance(raw, dict):
        problems.append("paths: must be a table")
    else:
        for key, value in raw.items():
            if key not in DEFAULT_PATHS:
                problems.append(f"paths.{key}: unknown key")
            elif isinstance(value, str) and value != "":
                values[key] = value
            else:
                problems.append(f"paths.{key}: must be a non-empty string")
    resolved = {key: _resolve_path(value, home=home, folder=folder) for key, value in values.items()}
    return Paths(
        panel=resolved["panel"],
        history=resolved["history"],
        ideas=resolved["ideas"],
        projects=resolved["projects"],
        briefings=resolved["briefings"],
        queues=resolved["queues"],
        transcripts=resolved["transcripts"],
        gpu_mode=resolved["gpu_mode"],
        active_model=resolved["active_model"],
        model_profiles=resolved["model_profiles"],
        disk=resolved["disk"],
        talks=resolved["talks"],
    )


def _text(value: object, place: str, problems: list[str]) -> str | None:
    if not isinstance(value, str) or not value.strip():
        problems.append(f"{place}: must be a non-blank string")
        return None
    return value


def _name(value: object, place: str, pattern: re.Pattern[str], what: str, problems: list[str]) -> str | None:
    if not isinstance(value, str):
        problems.append(f"{place}: must be a non-blank string")
        return None
    if not value.strip() or not pattern.fullmatch(value):
        problems.append(f"{place}: must be {what}")
    return value


def _required_name(
    entry: dict[str, Any],
    key: str,
    place: str,
    pattern: re.Pattern[str],
    what: str,
    problems: list[str],
    seen: set[str],
) -> str:
    if key not in entry:
        problems.append(f"{place}: missing")
        return ""
    value = _name(entry[key], place, pattern, what, problems)
    if value is None:
        return ""
    if value in seen:
        problems.append(f"{place}: already used by an earlier switch")
    else:
        seen.add(value)
    return value


def _required_text(entry: dict[str, Any], key: str, place: str, problems: list[str]) -> str:
    if key not in entry:
        problems.append(f"{place}: missing")
        return ""
    value = _text(entry[key], place, problems)
    return value if value is not None else ""


def _guarded(entry: dict[str, Any], place: str, problems: list[str]) -> bool:
    if "guarded" not in entry:
        return False
    value = entry["guarded"]
    if type(value) is not bool:
        problems.append(f"{place}: must be true or false")
        return False
    return value


def _parse_switch(
    entry: dict[str, Any],
    index: int,
    problems: list[str],
    seen_ids: set[str],
    seen_units: set[str],
) -> Switch:
    prefix = f"switch[{index}]"
    for key in entry:
        if key not in _SWITCH_KEYS:
            problems.append(f"{prefix}.{key}: unknown key")
    place = f"{prefix}.consequence"
    consequence = _required_text(entry, "consequence", place, problems) if "consequence" in entry else ""
    return Switch(
        id=_required_name(entry, "id", f"{prefix}.id", SWITCH_ID, "a switch id", problems, seen_ids),
        unit=_required_name(entry, "unit", f"{prefix}.unit", UNIT_NAME, "a unit name", problems, seen_units),
        title=_required_text(entry, "title", f"{prefix}.title", problems),
        purpose=_required_text(entry, "purpose", f"{prefix}.purpose", problems),
        group=_required_text(entry, "group", f"{prefix}.group", problems),
        guarded=_guarded(entry, f"{prefix}.guarded", problems) or bool(consequence),
        consequence=consequence,
    )


def _parse_agents(raw: object, problems: list[str], *, home: Path) -> dict[str, tuple[str, ...]]:
    """The [agents] table: each value a program with its arguments. "~/" at the start of the program is `home`."""
    commands: dict[str, tuple[str, ...]] = {"orchestrator": (), "recorder": ()}
    if not isinstance(raw, dict):
        problems.append("agents: must be a table")
        return commands
    for key, value in raw.items():
        if key not in commands:
            problems.append(f"agents.{key}: unknown key")
        elif not isinstance(value, list) or not value or any(not isinstance(x, str) or not x for x in value):
            problems.append(f"agents.{key}: must be a list of non-empty strings, the program first")
        else:
            commands[key] = (str(_resolve_path(value[0], home=home, folder=home)), *value[1:])
    return commands


def _parse_switches(raw: object, problems: list[str]) -> tuple[Switch, ...]:
    if not isinstance(raw, list) or any(not isinstance(entry, dict) for entry in raw):
        problems.append("switch: must be a list of tables")
        return ()
    seen_ids: set[str] = set()
    seen_units: set[str] = set()
    return tuple(
        _parse_switch(entry, index, problems, seen_ids, seen_units) for index, entry in enumerate(raw)
    )


def parse_config(text: str, *, home: Path, folder: Path) -> Config:
    """Check the text of a switchboard file and return it with defaults filled in.

    The file has four optional parts: a [deck] table, a [paths] table, an [agents] table, and any number of [[switch]]
    tables.
    An empty text is valid: all defaults and no switches.

    [deck]
      port         a whole number from 1024 to 65535; default DEFAULT_PORT
      time_zone    a name from the time zone database, such as "Asia/Kolkata"; default "UTC"
      extra_hosts  a list of names that match HOST_NAME once lower-cased; stored lower-cased; default empty
      model_url    must start with "http://"; stored without slashes at its end; default DEFAULT_MODEL_URL
    [paths]
      the keys of DEFAULT_PATHS, each a non-empty string. "~" alone or "~/..." starts at `home`; any other
      relative path starts at `folder` (the folder that holds the file).
    [agents]
      orchestrator, recorder   each a list of non-empty strings: the program ("~/..." or an absolute path), then its
                               arguments; default empty, which means that there is none
    [[switch]]
      id, unit, title, purpose, group   required, strings that are not blank
      guarded                           true or false; default false
      consequence                       a string that is not blank; default "". It makes the switch guarded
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
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError([f"switchboard: not valid TOML: {error}"]) from error
    problems: list[str] = []
    for key in data:
        if key not in {"deck", "paths", "agents", "switch"}:
            problems.append(f"{key}: unknown key")
    port, time_zone, extra_hosts, model_url = (
        _deck(data["deck"], problems)
        if "deck" in data
        else (
            DEFAULT_PORT,
            ZoneInfo("UTC"),
            (),
            DEFAULT_MODEL_URL,
        )
    )
    paths = (
        _parse_paths(data["paths"], problems, home=home, folder=folder)
        if "paths" in data
        else _parse_paths({}, problems, home=home, folder=folder)
    )
    switches = _parse_switches(data["switch"], problems) if "switch" in data else ()
    agents = _parse_agents(data.get("agents", {}), problems, home=home)
    if problems:
        raise ConfigError(problems)
    return Config(
        port=port,
        time_zone=time_zone,
        extra_hosts=extra_hosts,
        model_url=model_url,
        paths=paths,
        switches=switches,
        orchestrator=agents["orchestrator"],
        recorder=agents["recorder"],
    )


def load_config(path: Path, *, home: Path) -> Config:
    """Read `path` as UTF-8 and return `parse_config` of it, with `folder` the absolute folder of `path`.

    Raises ConfigError as `parse_config` does, and with one problem that starts with the path when the file
    cannot be read or is not UTF-8.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError([f"{path}: cannot be read: {error}"]) from error
    return parse_config(text, home=home, folder=path.absolute().parent)
