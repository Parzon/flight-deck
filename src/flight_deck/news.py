"""Today's briefing items, from the folder where the briefing leaves one folder per day.

A day folder is named "2026-12-29" and is finished when it holds `meta.json`. The items come from web pages,
so everything in them is untrusted: it is passed on as plain text, and only real web links are kept.
"""

import json
import math
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from flight_deck.reading import SourceError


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
    if not isinstance(meta, dict) or not isinstance(meta.get("items"), list):
        raise SourceError("meta is not an object with a list called 'items'")
    items: list[NewsItem] = []
    for entry in meta["items"]:
        item = _parse_item(entry)
        if item is not None:
            items.append(item)
    return tuple(items)


def read_news(outbox: Path, today: date) -> News:
    """The newest finished briefing of today or yesterday.

    `today` is the owner's local day. Yesterday's is used until today's is written; the panel shows its date.
    Folders for other days, folders without `meta.json` and names such as "2026-12-29.tmp" (a day that is still
    being written) are never used.

    Raises SourceError when neither day is finished: "no briefing for 2026-12-29 or the day before". Also when
    the newest of the two cannot be read or parsed; the message names the file.
    """
    for day in (today, today - timedelta(days=1)):
        meta_path = outbox / day.isoformat() / "meta.json"
        if not meta_path.exists():
            continue
        return News(date=day, items=_read_items(meta_path))
    raise SourceError(f"no briefing for {today.isoformat()} or the day before")


def _read_items(meta_path: Path) -> tuple[NewsItem, ...]:
    try:
        text = meta_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise SourceError(f"{meta_path} cannot be read: {error}") from error
    try:
        meta = json.loads(text)
    except json.JSONDecodeError as error:
        raise SourceError(f"{meta_path} is not JSON: {error}") from error
    try:
        return parse_items(meta)
    except SourceError as error:
        raise SourceError(f"{meta_path}: {error}") from error


def _parse_item(entry: object) -> NewsItem | None:
    if isinstance(entry, str):
        host = _host(entry)
        if host is None:
            return None
        return NewsItem(title=entry, url=entry, source=host, summary="", score=None)
    if not isinstance(entry, dict):
        return None
    url = entry.get("url")
    if not isinstance(url, str):
        return None
    host = _host(url)
    if host is None:
        return None
    title = _usable_text(entry.get("title"))
    source = _usable_text(entry.get("source"))
    summary = entry.get("summary")
    return NewsItem(
        title=title if title is not None else url,
        url=url,
        source=source if source is not None else host,
        summary=summary if isinstance(summary, str) else "",
        score=_score(entry.get("score")),
    )


def _host(url: str) -> str | None:
    if any(ord(character) <= 32 or ord(character) == 127 for character in url):
        return None
    lowered = url.lower()
    if not (lowered.startswith("http://") or lowered.startswith("https://")):
        return None
    try:
        parts = urlsplit(url)
        _ = parts.port
        host = parts.hostname
    except ValueError:
        return None
    if not host:
        return None
    return host.lower()


def _usable_text(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value
    return None


def _score(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        score = float(value)
    except OverflowError:
        return None
    if not math.isfinite(score):
        return None
    return score
