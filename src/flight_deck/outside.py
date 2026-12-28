"""The two real doors to the outside: run a program, fetch a local URL.

Everything else takes these as arguments (`run: Run`, `fetch: Fetch`), so tests replace them with plain
functions. Both have a time limit and raise `SourceError` with a reason fit for the panel.
"""

import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from flight_deck.reading import SourceError

MOST_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class CommandResult:
    """What a finished program left behind. `code` 0 means it worked."""

    code: int
    out: str
    err: str = ""


type Run = Callable[[Sequence[str], float], CommandResult]
"""run(arguments, timeout_seconds): raises SourceError if the program is absent or too slow."""

type Fetch = Callable[[str, float], str]
"""fetch(url, timeout_seconds): the body as text; raises SourceError for every kind of failure."""


def run_command(arguments: Sequence[str], timeout_seconds: float) -> CommandResult:
    """Run a program from an argument list, never through a shell. A non-zero exit is not an error here.

    Raises SourceError when the program is not installed or has not finished after `timeout_seconds`.
    """
    name = arguments[0]
    try:
        done = subprocess.run(
            list(arguments),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise SourceError(f"{name} timed out after {timeout_seconds:g} s") from error
    except OSError as error:
        raise SourceError(f"{name} cannot be started: {error.strerror}") from error
    return CommandResult(done.returncode, done.stdout, done.stderr)


def fetch_text(url: str, timeout_seconds: float) -> str:
    """GET `url` and return the body as UTF-8 text. Raises SourceError for a refusal, a timeout, an HTTP
    error status, or a body over `MOST_BYTES`.
    """
    try:
        with urllib.request.urlopen(url, timeout=timeout_seconds) as answer:
            body = answer.read(MOST_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise SourceError(f"{url} answered {error.code}") from error
    except OSError as error:
        raise SourceError(f"{url} does not answer: {getattr(error, 'reason', error)}") from error
    if len(body) > MOST_BYTES:
        raise SourceError(f"{url} sent more than {MOST_BYTES} bytes")
    return body.decode("utf-8", errors="replace")
