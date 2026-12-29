"""Keep talks with the orchestrator: one JSON file per talk, written before anything is asked.

So a crash or a power cut never loses what the owner typed, and an unanswered question is still there afterwards.
"""

import json
import logging
import re
import secrets
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from flight_deck.files import write_atomically
from flight_deck.reading import iso_time

TALK_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{8}")
MOST_CHARACTERS = 4000
MOST_MESSAGES = 60
MOST_TITLE = 70
STATES = ("ready", "thinking", "writing", "sent")
"""ready: the owner's turn. thinking: a reply is on its way. writing: a brief is on its way. sent: closed, with Claude."""

log = logging.getLogger(__name__)


class TalkError(ValueError):
    """The request cannot be done with this text or this talk. str() says why, for the owner."""


class UnknownTalkError(Exception):
    """There is no talk with this id."""


class BusyError(Exception):
    """The orchestrator is still answering. str() says so, for the owner."""


@dataclass(frozen=True)
class Message:
    """One thing that was said. `who` is "owner" or "deck"."""

    who: str
    text: str
    at: str


@dataclass(frozen=True)
class Talk:
    """One talk. `problem` says why the last turn failed, `brief` is the text proposed for Claude Code."""

    id: str
    title: str
    started_at: str
    changed_at: str
    state: str = "ready"
    messages: tuple[Message, ...] = ()
    brief: str | None = None
    idea_id: str | None = None
    problem: str | None = None
    attempts: int = 0


def checked_text(text: str, most: int = MOST_CHARACTERS) -> str:
    """`text` without white space around it. Raises TalkError when it is empty, too long, or not real text."""
    clean = text.strip()
    if not clean:
        raise TalkError("there is no text")
    if len(clean) > most:
        raise TalkError(f"the text is longer than {most} characters")
    try:
        clean.encode("utf-8")
    except UnicodeEncodeError as error:
        raise TalkError("the text cannot be written as UTF-8") from error
    return clean


def title_of(text: str) -> str:
    """The first line of `text`, cut at a word to at most MOST_TITLE characters."""
    line = " ".join(text.strip().split("\n")[0].split())
    if len(line) <= MOST_TITLE:
        return line
    return line[: MOST_TITLE - 1].rsplit(" ", 1)[0] + "…"


def _from_json(data: Any) -> Talk:
    """Raises TypeError, KeyError or ValueError when `data` is not a talk."""
    messages = tuple(Message(**message) for message in data["messages"])
    talk = Talk(**{**data, "messages": messages})
    texts = [
        talk.id,
        talk.title,
        talk.started_at,
        talk.changed_at,
        *(value for m in messages for value in (m.who, m.text, m.at)),
    ]
    if talk.state not in STATES or any(not isinstance(text, str) for text in texts):
        raise ValueError("not a talk")
    return talk


class TalkBox:
    """The folder of talks. May be used by several threads at once."""

    def __init__(self, folder: Path, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._folder = folder
        self._clock = clock
        self._lock = threading.RLock()

    def now(self) -> str:
        """The present as ISO text."""
        return iso_time(self._clock())

    def start(self, text: str) -> Talk:
        """A new talk that begins with the owner's `text` and waits for a reply. Raises TalkError for a bad text."""
        clean = checked_text(text)
        now = self.now()
        talk_id = f"{self._clock().astimezone(UTC):%Y%m%d-%H%M%S}-{secrets.token_hex(4)}"
        talk = Talk(talk_id, title_of(clean), now, now, "thinking", (Message("owner", clean, now),))
        self._write(talk)
        return talk

    def get(self, talk_id: str) -> Talk:
        """Raises UnknownTalkError for an id that is not known, not an id at all, or whose file is damaged."""
        if not TALK_ID.fullmatch(talk_id):
            raise UnknownTalkError(talk_id)
        talk = self._read(self._folder / f"{talk_id}.json")
        if talk is None:
            raise UnknownTalkError(talk_id)
        return talk

    def all(self) -> list[Talk]:
        """Every talk, the last changed first. A damaged file is logged and left out."""
        try:
            files = [
                path
                for path in self._folder.iterdir()
                if TALK_ID.fullmatch(path.stem) and path.suffix == ".json"
            ]
        except FileNotFoundError:
            return []
        talks = [talk for talk in map(self._read, files) if talk is not None]
        return sorted(talks, key=lambda talk: (talk.changed_at, talk.id), reverse=True)

    def change(self, talk_id: str, how: Callable[[Talk], Talk]) -> Talk:
        """Replace a talk by `how` of it, as one step: no other change can come between. Errors of `how` pass through."""
        with self._lock:
            talk = replace(how(self.get(talk_id)), changed_at=self.now())
            self._write(talk)
            return talk

    def _write(self, talk: Talk) -> None:
        self._folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        content = json.dumps(asdict(talk), ensure_ascii=True, indent=1).encode("ascii")
        write_atomically(self._folder / f"{talk.id}.json", content)

    def _read(self, path: Path) -> Talk | None:
        try:
            talk = _from_json(json.loads(path.read_bytes()))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
            log.warning("%s is not a talk: %s", path.name, type(error).__name__)
            return None
        return talk if talk.id == path.stem else None
