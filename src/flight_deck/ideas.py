"""Save and list ideas. One Markdown file per idea, in a folder that Claude Code also reads and edits.

A file looks like this. Claude or the owner changes `status` later, by hand:

    ---
    id: 20261229-003000-5d41402a
    status: open
    created: 2026-12-29T00:30:00Z
    ---

    the text, exactly as it was typed
"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

MOST_CHARACTERS = 4000
SAME_IDEA_SECONDS = 60
LATEST = 5
STATUSES = ("open", "taken", "done", "rejected")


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
    raise NotImplementedError


class IdeaBox:
    """The folder of ideas. `save` may be called from several threads at once."""

    def __init__(self, folder: Path) -> None:
        raise NotImplementedError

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
        raise NotImplementedError

    def all(self) -> tuple[Idea, ...]:
        """Every idea in the folder, newest first, then by id. Files that do not end in ".md" and files that are not
        ideas are left out. Without a folder there are none yet.

        Raises SourceError when the folder or a file cannot be read. A file that disappears meanwhile is left out.
        """
        raise NotImplementedError

    def summary(self) -> IdeaSummary:
        """How many ideas are open, and the LATEST newest ones of any status. Raises SourceError as `all` does."""
        raise NotImplementedError
