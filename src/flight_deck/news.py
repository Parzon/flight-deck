"""Today's briefing items, from the folder where the briefing leaves one folder per day.

A day folder is named "2026-12-29" and is finished when it holds `meta.json`. The items come from web pages,
so everything in them is untrusted: it is passed on as plain text, and only real web links are kept.
"""

from dataclasses import dataclass
from datetime import date
from pathlib import Path


@dataclass(frozen=True)
class NewsItem:
    """One item of the briefing. `score` is None when the item was not scored."""

    title: str
    url: str
    source: str
    summary: str
    score: float | None


@dataclass(frozen=True)
class News:
    """The items of one day, in the briefing's own order."""

    date: date
    items: tuple[NewsItem, ...]


def parse_items(meta: object) -> tuple[NewsItem, ...]:
    """The items of a day from its parsed `meta.json`, which looks like

        {"date": "2026-12-29", "items": [
            {"title": "Tiny Tutors", "url": "https://arxiv.example/abs/1", "source": "arxiv",
             "summary": "A small tutor.", "score": 21.5},
            "https://lab.example/note"]}

    An item is an object or only its URL as text; both kinds may be mixed. An item whose URL is absent or does
    not start with "http://" or "https://" (in any mix of capitals) followed by a host is left out: a
    "javascript:" link must never reach the panel. Missing or wrong fields get replacements:
      title    the URL
      source   the host name of the URL, lower-cased, without port: "lab.example"
      summary  ""
      score    None (true, false, NaN and infinities are not scores)
    A title or source that is only white space counts as missing.

    Raises SourceError when `meta` is not an object with a list called "items".
    """
    raise NotImplementedError


def read_news(outbox: Path, today: date) -> News:
    """The newest finished briefing of today or yesterday.

    `today` is the owner's local day. Yesterday's is used until today's is written; the panel shows its date.
    Folders for other days, folders without `meta.json` and names such as "2026-12-29.tmp" (a day that is still
    being written) are never used.

    Raises SourceError when neither day is finished: "no briefing for 2026-12-29 or the day before". Also when
    the newest of the two cannot be read or parsed; the message names the file.
    """
    raise NotImplementedError
