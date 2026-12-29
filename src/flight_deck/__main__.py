"""Command line entry point, and the one place where all parts are put together.

    python -m flight_deck serve         run the panel until it is stopped
    python -m flight_deck state         measure once and print the state as JSON
    python -m flight_deck check-config  say whether the switchboard file can be used

All three take --config PATH; the default is "switchboard.toml" in the current folder. Exit codes: 0 all is well,
1 the panel cannot start, 2 the command line or the switchboard is wrong.
"""

import argparse
import json
import logging
import os
import shutil
import signal
import sqlite3
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import Any

from flight_deck import __version__
from flight_deck.claude_usage import UsageReader
from flight_deck.config import Config, ConfigError, load_config
from flight_deck.gpu import read_gpu, read_mode
from flight_deck.guard import allowed_hosts
from flight_deck.history import History, HistoryError
from flight_deck.host import read_host
from flight_deck.ideas import Idea, IdeaBox
from flight_deck.log_book import LogBook
from flight_deck.model_server import DayTotals, ModelReader
from flight_deck.news import read_news
from flight_deck.orchestrator import Orchestrator
from flight_deck.outside import Fetch, Run, fetch_text, make_ask, run_command
from flight_deck.projects import describe_projects, read_projects
from flight_deck.queues import read_queues
from flight_deck.reading import SourceError
from flight_deck.sampler import run_sampler, take_sample
from flight_deck.services import ServiceState, read_services, switch_service
from flight_deck.state import StateReader
from flight_deck.talks import TalkBox
from flight_deck.web import ADDRESS, Deck, make_server

EXIT_OK = 0
EXIT_CANNOT_START = 1
EXIT_USAGE = 2

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Parts:
    """The parts that the commands use, put together. `totals` gives today's tokens as they must be saved."""

    states: StateReader
    totals: Callable[[], DayTotals | None]
    ideas: IdeaBox
    orchestrator: Orchestrator | None = None


def assemble(
    config: Config, *, saved: DayTotals | None, run: Run, fetch: Fetch, proc: Path = Path("/proc")
) -> Parts:
    """Give every source what it needs from `config` and build the StateReader. Reads and writes nothing yet.

    The sections are, in this order: host, gpu, model, claude, queues, services, news, projects, ideas, and log
    when there is a recorder. The owner's
    day for news is the local day of `now` in the switchboard's time zone. `cores` is the number of CPUs of the
    machine. `saved` goes to the ModelReader, and `totals` returns that reader's `totals`.
    """

    def read_current_mode() -> str:
        return read_mode(config.paths.gpu_mode)

    model_reader = ModelReader(
        fetch,
        config.model_url,
        config.time_zone,
        saved=saved,
        mode=read_current_mode,
        active_model=config.paths.active_model,
        profiles=config.paths.model_profiles,
    )
    usage_reader = UsageReader(config.paths.transcripts, config.time_zone)
    idea_box = IdeaBox(config.paths.ideas)
    cores = os.cpu_count() or 1

    def current_totals() -> DayTotals | None:
        return model_reader.totals

    sources: dict[str, Callable[[datetime], object]] = {
        "host": lambda now: read_host(proc, config.paths.disk, disk_usage=shutil.disk_usage, cores=cores),
        "gpu": lambda now: read_gpu(run, config.paths.gpu_mode),
        "model": model_reader.read,
        "claude": usage_reader.read,
        "queues": lambda now: read_queues(config.paths.queues, now, config.time_zone),
        "services": lambda now: read_services(config.switches, run),
        "news": lambda now: read_news(config.paths.briefings, now.astimezone(config.time_zone).date()),
        "projects": lambda now: read_projects(config.paths.projects),
        "ideas": lambda now: idea_box.summary(),
    }
    log_book = LogBook(config.recorder, run) if config.recorder else None
    if log_book is not None:
        sources["log"] = log_book.read
    states = StateReader(sources, version=__version__, mode=read_current_mode)

    def background() -> str:
        """What the orchestrator should know: the projects, and what last happened. A part that fails says so."""
        parts = [
            (
                "PROJECTS (number, title, verdict, status, in one line)",
                lambda: describe_projects(config.paths.projects),
            )
        ]
        if log_book is not None:
            parts.append(("RECORD OF THE SERVER", log_book.tell))
        return "\n\n".join(f"{title}\n{_or_why(read)}" for title, read in parts)

    orchestrator = None
    if config.orchestrator:
        orchestrator = Orchestrator(
            TalkBox(config.paths.talks),
            make_ask(config.orchestrator),
            background,
            lambda text, marker: idea_box.save_once(text, marker, datetime.now(UTC)),
        )
    return Parts(states=states, totals=current_totals, ideas=idea_box, orchestrator=orchestrator)


def _or_why(read: Callable[[], str]) -> str:
    try:
        return read()
    except SourceError as error:
        return f"not available: {error}"


def _open_history(path: Path) -> History | None:
    """Open the history at `path`, or print one line on standard error and return None."""
    try:
        return History(path)
    except (HistoryError, OSError, sqlite3.Error) as error:
        print(f"cannot open history {path}: {error}", file=sys.stderr)
        return None


def _deck_for(config: Config, parts: Parts, history: History, *, run: Run) -> Deck:
    """The web part's needs, bound to `parts` and `history`."""

    def read_state() -> dict[str, Any]:
        return parts.states.read().as_json()

    def read_points(metric: str, minutes: int) -> list[tuple[datetime, float | None]]:
        return history.points(metric, minutes, datetime.now(UTC))

    def switch(service_id: str, on: bool, confirmed: bool) -> ServiceState:
        return switch_service(config.switches, service_id, on=on, confirmed=confirmed, run=run)

    def save_idea(text: str) -> Idea:
        return parts.ideas.save(text, datetime.now(UTC))

    return Deck(
        read_state=read_state,
        read_points=read_points,
        switch=switch,
        save_idea=save_idea,
        panel=config.paths.panel,
        hosts=allowed_hosts(config.port, config.extra_hosts),
        orchestrator=parts.orchestrator,
        consequences={switch.id: switch.consequence for switch in config.switches if switch.consequence},
    )


def _run_sampler(parts: Parts, history: History, stop: threading.Event, failed: threading.Event) -> None:
    """Run the sampler; when it ends through an exception, log it and ask for the panel to stop."""

    def sample() -> None:
        take_sample(parts.states.read, history, parts.totals)

    try:
        run_sampler(sample, stop)
    except Exception:
        log.exception("the sampler ended with an error")
        failed.set()
        stop.set()


def serve(config: Config, stop: threading.Event, *, run: Run, fetch: Fetch) -> int:
    """Run the panel and the sampler until `stop` is set, then return EXIT_OK.

    Opens the history, assembles the parts with the totals that were saved there, starts the server on `config.port`
    and the sampler (`take_sample` in `run_sampler`), each in its own thread, and logs the panel's address at the level
    INFO. When `stop` is set, the server is shut down, the sampler is waited for and the history is closed.

    If the sampler ends through an exception, that is logged, everything is closed in the same way, and the result is
    EXIT_CANNOT_START: systemd then starts the service again, instead of a panel that runs on without its graphs.

    Also EXIT_CANNOT_START, with one line on standard error that says why, when the history cannot be opened
    (HistoryError, OSError, sqlite3.Error) or the port is taken. Nothing is left open or running then.
    """
    history = _open_history(config.paths.history)
    if history is None:
        return EXIT_CANNOT_START
    try:
        parts = assemble(config, saved=history.load_totals(), run=run, fetch=fetch)
        try:
            server = make_server(_deck_for(config, parts, history, run=run), config.port)
        except OSError as error:
            print(f"cannot start panel on {ADDRESS}:{config.port}: {error}", file=sys.stderr)
            return EXIT_CANNOT_START
        failed = threading.Event()
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        sampler_thread = threading.Thread(
            target=_run_sampler, args=(parts, history, stop, failed), daemon=True
        )
        server_thread.start()
        if parts.orchestrator is not None:
            parts.orchestrator.resume()
        sampler_thread.start()
        log.info("panel at http://%s:%s", ADDRESS, config.port)
        while not stop.is_set() and sampler_thread.is_alive():
            stop.wait(0.1)
        server.shutdown()
        server.server_close()
        sampler_thread.join()
        server_thread.join()
        return EXIT_CANNOT_START if failed.is_set() else EXIT_OK
    finally:
        history.close()


def _print_state(config: Config, *, run: Run, fetch: Fetch) -> int:
    """The `state` command: load the saved totals, measure once, print the state as JSON."""
    history = _open_history(config.paths.history)
    if history is None:
        return EXIT_CANNOT_START
    try:
        parts = assemble(config, saved=history.load_totals(), run=run, fetch=fetch)
        print(json.dumps(parts.states.read().as_json(), indent=2))
        return EXIT_OK
    finally:
        history.close()


def _serve_until_signal(config: Config, *, run: Run, fetch: Fetch) -> int:
    """The `serve` command: `serve` with logging at INFO, until SIGTERM or SIGINT arrives."""
    logging.basicConfig(level=logging.INFO)
    stop = threading.Event()

    def handle_signal(signum: int, frame: FrameType | None) -> None:
        stop.set()

    previous_term = signal.signal(signal.SIGTERM, handle_signal)
    previous_int = signal.signal(signal.SIGINT, handle_signal)
    try:
        return serve(config, stop, run=run, fetch=fetch)
    finally:
        signal.signal(signal.SIGTERM, previous_term)
        signal.signal(signal.SIGINT, previous_int)


def main(argv: Sequence[str] | None = None, *, run: Run = run_command, fetch: Fetch = fetch_text) -> int:
    """Parse the arguments, run the command, return the exit code.

    Without a command, print the help and return EXIT_OK. A wrong command line ends in SystemExit with code 2, as
    argparse does.

    Every command loads the switchboard first, with the user's home folder. On ConfigError each problem is printed on
    a line of its own on standard error and the result is EXIT_USAGE.

      check-config  prints "PATH: ok, N switches" and does nothing else
      state         prints the state as JSON, indented by 2. The totals saved in the history are used but not
                    changed. A history that cannot be opened is reported as in `serve`, with the same exit code
      serve         `serve`, with logging at the level INFO, until SIGTERM or SIGINT arrives
    """
    parser = argparse.ArgumentParser(
        prog="flight_deck",
        description="A cockpit for a home AI server: switches, gauges, queues, news and an idea box.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")
    for name, summary in (
        ("serve", "run the panel until it is stopped"),
        ("state", "measure once and print the state as JSON"),
        ("check-config", "say whether the switchboard file can be used"),
    ):
        command = commands.add_parser(name, help=summary, description=summary)
        command.add_argument(
            "--config", type=Path, default=Path("switchboard.toml"), help="the switchboard file"
        )
    arguments = parser.parse_args(argv)
    if arguments.command is None:
        parser.print_help()
        return EXIT_OK

    try:
        config = load_config(arguments.config, home=Path.home())
    except ConfigError as error:
        for problem in error.problems:
            print(problem, file=sys.stderr)
        return EXIT_USAGE

    if arguments.command == "check-config":
        print(f"{arguments.config}: ok, {len(config.switches)} switches")
        return EXIT_OK
    if arguments.command == "state":
        return _print_state(config, run=run, fetch=fetch)
    if arguments.command == "serve":
        return _serve_until_signal(config, run=run, fetch=fetch)
    return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
