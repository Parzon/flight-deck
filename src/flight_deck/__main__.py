"""Command line entry point."""

import argparse
import sys
from collections.abc import Sequence

from flight_deck import __version__


def main(argv: Sequence[str] | None = None) -> int:
    """Parse the arguments, run the command, return the exit code."""
    parser = argparse.ArgumentParser(
        prog="flight_deck",
        description="A cockpit for a home AI server: switches, gauges, queues, news and an idea box.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.parse_args(argv)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
