"""Save and list ideas. One Markdown file per idea, in a folder that Claude Code also reads and edits.

A file looks like this. Claude or the owner changes `status` later, by hand:

    ---
    id: 20261229-003000-5d41402a
    status: open
    created: 2026-12-29T00:30:00Z
    ---

    the text, exactly as it was typed
"""

import hashlib
import os
import tempfile
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from flight_deck.reading import SourceError, iso_time

MOST_CHARACTERS = 4000
SAME_IDEA_SECONDS = 60
LATEST = 5
STATUSES = ("open", "taken", "done", "rejected")

_SAVE_LOCK = threading.Lock()


class IdeaError(ValueError):
    """The text cannot be saved as an idea. str() says why, for the person who typed it."""


@dataclass(frozen=True)
class Idea:
    """One idea. `at` is when it was written, in UTC, to the second."""

    id: str
    text: str
    at: datetime
    status: str


@dataclass(frozen=True)
class IdeaSummary:
    """What the panel shows: how many are open, and the LATEST newest of any status, newest first."""

    open: int
    latest: tuple[Idea, ...]


def _without_carriage_return(line: str) -> str:
    """`line` without the one carriage return a CRLF line ending leaves behind."""
    return line[:-1] if line.endswith("\r") else line


def _store_header(headers: dict[str, str], line: str) -> None:
    """Store one header line, split at the first colon. Lines without a colon are ignored."""
    if ":" not in line:
        return
    key, _, value = line.partition(":")
    headers[key.strip()] = value.strip()


def _header_and_body(text: str) -> tuple[dict[str, str], str] | None:
    """The header lines and the body after the closing "---", or None when there is no such header.

    Lines are split on "\\n" only, so other line separators in the body stay untouched. One empty
    line after the closing line is removed; nothing else in the body is changed.
    """
    first_end = text.find("\n")
    if first_end == -1 or _without_carriage_return(text[:first_end]) != "---":
        return None
    headers: dict[str, str] = {}
    position = first_end + 1
    while True:
        end = text.find("\n", position)
        if end == -1:
            if _without_carriage_return(text[position:]) != "---":
                return None
            return headers, ""
        line = _without_carriage_return(text[position:end])
        if line == "---":
            body = text[end + 1 :]
            if body.startswith("\r\n"):
                body = body[2:]
            elif body.startswith("\n"):
                body = body[1:]
            return headers, body
        _store_header(headers, line)
        position = end + 1


def _parse_created(value: str) -> datetime | None:
    """A timezone-aware time as UTC to the second, or None when it does not parse or has no time zone."""
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(UTC).replace(microsecond=0)


def parse_idea(content: bytes) -> Idea | None:
    """Read one idea file. None when it is not one, such as a README in the same folder.

    A file is an idea when it is UTF-8, its first line is "---", and before the next line that is "---" there are an
    `id` that is not blank and a `created` time with a time zone. Each header line is "key: value", split at the
    first colon, with white space around both ignored; other keys are allowed and ignored.

    `status` is compared without regard to capitals. An absent status, or one that is not in STATUSES, counts as
    "open": a typing mistake must not make an idea disappear.

    The text is everything after the closing line, without the one empty line that follows it. Nothing else is
    changed: line endings, spaces and a missing newline at the end stay as they are.
    """
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return None
    parsed = _header_and_body(text)
    if parsed is None:
        return None
    headers, body = parsed
    idea_id = headers.get("id", "")
    if not idea_id:
        return None
    created_value = headers.get("created")
    if created_value is None:
        return None
    created = _parse_created(created_value)
    if created is None:
        return None
    status = headers.get("status", "open").lower()
    if status not in STATUSES:
        status = "open"
    return Idea(id=idea_id, text=body, at=created, status=status)


def _encode_text(text: str) -> bytes:
    """The text as UTF-8 bytes, or IdeaError when it cannot be an idea."""
    if not text.strip():
        raise IdeaError("the idea is empty")
    if len(text) > MOST_CHARACTERS:
        raise IdeaError(f"the idea is longer than {MOST_CHARACTERS} characters")
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise IdeaError("the idea cannot be written as UTF-8") from error


def _idea_id(moment: datetime, encoded: bytes) -> str:
    """The id for an idea at `moment` (UTC, to the second) with the given UTF-8 text."""
    return f"{moment:%Y%m%d-%H%M%S}-{hashlib.sha256(encoded).hexdigest()[:8]}"


def _file_content(idea_id: str, moment: datetime, encoded: bytes) -> bytes:
    """The whole file for a new idea, as bytes so the text keeps its exact line endings."""
    header = f"---\nid: {idea_id}\nstatus: open\ncreated: {iso_time(moment)}\n---\n\n".encode()
    return header + encoded


def _write_atomically(destination: Path, content: bytes) -> None:
    """Write `content` to `destination` via a temporary file in the same folder, synced and renamed.

    On an OSError the temporary file is removed and the error is passed on.
    """
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=destination.parent, prefix=f".{destination.stem}-", suffix=".tmp", delete=False
        ) as handle:
            temporary_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, destination)
    except OSError:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise


class IdeaBox:
    """The folder of ideas. `save` may be called from several threads at once."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def save(self, text: str, now: datetime) -> Idea:
        """Write a new idea with status "open" and return it. `now` is timezone-aware.

        If an idea with exactly the same text was created within SAME_IDEA_SECONDS of `now` (the limit included), that
        idea is returned and nothing is written, also when another run of the program wrote it or two threads
        save at the same moment: a double click makes one idea.

        The id is the UTC time and the first 8 hexadecimal digits of the SHA-256 of the UTF-8 text:
        "20261229-003000-5d41402a". The file is the id and ".md". Nothing of the text gets into the file name.

        The folder is created if needed. The file appears complete or not at all: it is written under a temporary name
        in the same folder that does not end in ".md", synced, and renamed. If that fails, the temporary file is
        removed and the OSError is passed on.

        Raises IdeaError when the text is empty or only white space, longer than MOST_CHARACTERS, or cannot be
        written as UTF-8 (half of a surrogate pair, which JSON allows).
        """
        encoded = _encode_text(text)
        if now.tzinfo is None:
            raise ValueError(f"a time without a time zone: {now.isoformat()}")
        moment = now.astimezone(UTC).replace(microsecond=0)
        idea_id = _idea_id(moment, encoded)
        content = _file_content(idea_id, moment, encoded)
        with _SAVE_LOCK:
            existing = self._find_duplicate(text, moment)
            if existing is not None:
                return existing
            self._folder.mkdir(parents=True, exist_ok=True)
            _write_atomically(self._folder / f"{idea_id}.md", content)
        return Idea(id=idea_id, text=text, at=moment, status="open")

    def _find_duplicate(self, text: str, moment: datetime) -> Idea | None:
        """An existing idea with exactly `text` created within SAME_IDEA_SECONDS of `moment`, or None."""
        for idea in self.all():
            if idea.text == text and abs((idea.at - moment).total_seconds()) <= SAME_IDEA_SECONDS:
                return idea
        return None

    def all(self) -> tuple[Idea, ...]:
        """Every idea in the folder, newest first, then by id. Files that do not end in ".md" and files that are not
        ideas are left out. Without a folder there are none yet.

        Raises SourceError when the folder or a file cannot be read. A file that disappears meanwhile is left out.
        """
        try:
            entries = list(self._folder.iterdir())
        except FileNotFoundError:
            return ()
        except OSError as error:
            raise SourceError(f"{self._folder} cannot be listed: {error}") from error
        ideas: list[Idea] = []
        for entry in entries:
            if not entry.name.endswith(".md") or not entry.is_file():
                continue
            try:
                content = entry.read_bytes()
            except FileNotFoundError:
                continue
            except OSError as error:
                raise SourceError(f"{entry} cannot be read: {error}") from error
            idea = parse_idea(content)
            if idea is not None:
                ideas.append(idea)
        ideas.sort(key=lambda idea: idea.id)
        ideas.sort(key=lambda idea: idea.at, reverse=True)
        return tuple(ideas)

    def summary(self) -> IdeaSummary:
        """How many ideas are open, and the LATEST newest ones of any status. Raises SourceError as `all` does."""
        ideas = self.all()
        return IdeaSummary(
            open=sum(1 for idea in ideas if idea.status == "open"),
            latest=ideas[:LATEST],
        )
