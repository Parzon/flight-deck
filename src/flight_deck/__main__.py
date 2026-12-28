"""Command line entry point, and the one place where all parts are put together.

    python -m flight_deck serve         run the panel until it is stopped
    python -m flight_deck state         measure once and print the state as JSON
    python -m flight_deck check-config  say whether the switchboard file can be used

All three take --config PATH; the default is "switchboard.toml" in the current folder. Exit codes: 0 all is well,
1 the panel cannot start, 2 the command line or the switchboard is wrong.
"""

import argparse
import logging
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from flight_deck import __version__
from flight_deck.config import Config
from flight_deck.ideas import IdeaBox
from flight_deck.model_server import DayTotals
from flight_deck.outside import Fetch, Run, fetch_text, run_command
from flight_deck.state import StateReader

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


def assemble(
    config: Config, *, saved: DayTotals | None, run: Run, fetch: Fetch, proc: Path = Path("/proc")
) -> Parts:
    """Give every source what it needs from `config` and build the StateReader. Reads and writes nothing yet.

    The sections are, in this order: host, gpu, model, claude, queues, services, news, projects, ideas. The owner's
    day for news is the local day of `now` in the switchboard's time zone. `cores` is the number of CPUs of the
    machine. `saved` goes to the ModelReader, and `totals` returns that reader's `totals`.
    """
    raise NotImplementedError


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
    raise NotImplementedError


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

    raise NotImplementedError


if __name__ == "__main__":
    sys.exit(main())
