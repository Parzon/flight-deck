"""The real doors to the outside: run a program, fetch a local URL, ask an agent.

Everything else takes these as arguments (`run: Run`, `fetch: Fetch`, `ask: Ask`), so tests replace them with plain
functions. All have a time limit and raise `SourceError` with a reason fit for the panel.
"""

import json
import subprocess
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from flight_deck.reading import SourceError

MOST_BYTES = 8 * 1024 * 1024
ASK_SECONDS = 900.0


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


type Ask = Callable[[str, Callable[[dict[str, Any]], None]], str]
"""ask(prompt, watch): the agent's whole reply. `watch` gets every event on the way. Raises SourceError."""


def make_ask(command: Sequence[str], timeout_seconds: float = ASK_SECONDS) -> Ask:
    """An Ask that starts `command` for every prompt.

    The program reads the prompt from its standard input and prints one JSON object per line: {"activity": "..."},
    {"text": "..."} for the next piece of the reply, and at last {"reply": "..."} with all of it. Other lines are
    ignored. Without a reply the last line of its standard error is the reason. After `timeout_seconds` it is stopped.
    """

    def ask(prompt: str, watch: Callable[[dict[str, Any]], None]) -> str:
        try:
            agent = subprocess.Popen(
                list(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )
        except OSError as error:
            raise SourceError(f"{command[0]} cannot be started: {error.strerror}") from error
        errors: list[bytes] = []
        late = threading.Event()

        def stop() -> None:
            late.set()
            agent.terminate()

        timer = threading.Timer(timeout_seconds, stop)
        timer.daemon = True
        timer.start()
        with agent:
            assert agent.stdin and agent.stdout and agent.stderr  # they are pipes, see above
            reader = threading.Thread(target=lambda: errors.append(agent.stderr.read()), daemon=True)  # type: ignore[union-attr]
            reader.start()
            try:
                agent.stdin.write(prompt.encode("utf-8", errors="replace"))
                agent.stdin.close()
            except BrokenPipeError:
                pass  # it ended early; its standard error says why
            reply = _read_events(agent.stdout, watch)
            agent.wait()
            timer.cancel()
            reader.join(1)
        if late.is_set():
            raise SourceError(f"no answer within {timeout_seconds:g} s")
        if reply is None:
            lines = b"".join(errors).decode("utf-8", errors="replace").strip().splitlines()
            raise SourceError(lines[-1][:300] if lines else "the agent gave no reply")
        return reply

    return ask


def _read_events(lines: Iterable[bytes], watch: Callable[[dict[str, Any]], None]) -> str | None:
    reply = None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            if isinstance(event.get("reply"), str):
                reply = event["reply"]
            else:
                watch(event)
    return reply
