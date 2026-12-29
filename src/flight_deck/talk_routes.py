"""The requests about talks: which path does what, and which error is which status. `web` does the HTTP around it."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from flight_deck.ideas import IdeaError
from flight_deck.orchestrator import Orchestrator
from flight_deck.reading import to_json
from flight_deck.talks import BusyError, Talk, TalkError, UnknownTalkError

ROOT = "/api/talks"
MOST_LISTED = 30
READ = "GET, HEAD"
ACTIONS = ("brief", "retry", "idea")


@dataclass(frozen=True)
class Result:
    """Status and JSON value; `allow` for a 405."""

    status: int
    value: dict[str, Any]
    allow: str | None = None


def is_talk_path(path: str) -> bool:
    """Whether `path` belongs here."""
    return path == ROOT or path.startswith(f"{ROOT}/")


def allowed_methods(path: str) -> str | None:
    """The value of "Allow" for a path that exists, else None."""
    parts = path.removeprefix(ROOT).split("/")[1:]
    if len(parts) <= 1:
        return f"{READ}, POST"
    return "POST" if len(parts) == 2 and parts[1] in ACTIONS else None


def _line(talk: Talk) -> dict[str, Any]:
    return {"id": talk.id, "title": talk.title, "state": talk.state, "changed_at": talk.changed_at}


def _whole(orchestrator: Orchestrator, talk_id: str) -> dict[str, Any]:
    talk, live = orchestrator.look(talk_id)
    return {**to_json(talk), "live": None if live is None else to_json(live)}


def _text(body: dict[str, Any]) -> str:
    text = body.get("text")
    if not isinstance(text, str):
        raise TalkError("text must be a string")
    return text


def answer_talks(
    orchestrator: Orchestrator | None, method: str, path: str, read_json: Callable[[], dict[str, Any]]
) -> Result:
    """Do what a request asks for.

    GET  /api/talks            {"enabled", "talks": the latest MOST_LISTED}; also when there is no orchestrator
    POST /api/talks            {"text"}: start a talk; 201 with the talk
    GET  /api/talks/ID         the talk, with "live": null or {"text", "activity"}
    POST /api/talks/ID         {"text"}: the owner's next message
    POST /api/talks/ID/brief   {}: write the brief
    POST /api/talks/ID/retry   {}: ask again after a failure
    POST /api/talks/ID/idea    {"text"}: put this brief in the idea box and close the talk; 201 {"talk", "idea"}

    A bad text or a closed talk is 400, an unknown talk or path 404, a turn in progress 409. `read_json` is called only
    for a POST to a path that exists; what it raises passes through.
    """
    allow = allowed_methods(path)
    if allow is None:
        return Result(404, {"error": "not found"})
    if method not in allow.split(", "):
        return Result(405, {"error": "method not allowed"}, allow)
    if orchestrator is None:
        if path == ROOT and method != "POST":
            return Result(200, {"enabled": False, "talks": []})
        return Result(404, {"error": "there is no orchestrator"})
    return _do(orchestrator, method, path.removeprefix(ROOT).split("/")[1:], read_json)


def _do(
    orchestrator: Orchestrator, method: str, parts: list[str], read_json: Callable[[], dict[str, Any]]
) -> Result:
    try:
        if method != "POST":
            return Result(200, _read(orchestrator, parts))
        return _post(orchestrator, parts, read_json())
    except (TalkError, IdeaError) as error:
        return Result(400, {"error": str(error)})
    except UnknownTalkError:
        return Result(404, {"error": "there is no such talk"})
    except BusyError as error:
        return Result(409, {"error": str(error)})


def _read(orchestrator: Orchestrator, parts: list[str]) -> dict[str, Any]:
    if parts:
        return _whole(orchestrator, parts[0])
    return {"enabled": True, "talks": [_line(talk) for talk in orchestrator.talks()[:MOST_LISTED]]}


def _post(orchestrator: Orchestrator, parts: list[str], body: dict[str, Any]) -> Result:
    if not parts:
        return Result(201, _whole(orchestrator, orchestrator.start(_text(body)).id))
    talk_id, action = parts[0], parts[1] if len(parts) == 2 else ""
    if action == "idea":
        talk, idea = orchestrator.send(talk_id, _text(body))
        return Result(201, {"talk": {**to_json(talk), "live": None}, "idea": to_json(idea)})
    if action == "brief":
        orchestrator.write_brief(talk_id)
    elif action == "retry":
        orchestrator.try_again(talk_id)
    else:
        orchestrator.say(talk_id, _text(body))
    return Result(200, _whole(orchestrator, talk_id))
