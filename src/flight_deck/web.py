"""HTTP: serve the panel's files, /api/state, /api/history, the switches and the idea box.

`answer` decides everything and knows nothing about sockets. `make_server` puts it behind Python's own HTTP server,
on 127.0.0.1 only. See docs/state.md for the requests and answers.
"""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from flight_deck.ideas import Idea
from flight_deck.services import ServiceState

ADDRESS = "127.0.0.1"
SOCKET_TIMEOUT_SECONDS = 10
DEFAULT_MINUTES = 60
SECURITY_HEADERS = (
    (
        "Content-Security-Policy",
        "default-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    ),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
)
"""Sent with every answer. The policy allows scripts, styles and fonts from the panel itself and nothing inline."""

JSON_TYPE = "application/json; charset=utf-8"
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": JSON_TYPE,
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}
"""By file ending in lower case. Any other file is "application/octet-stream"."""

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Deck:
    """What the web part needs from the rest, as plain functions, and where the panel's files are.

    read_state()              the state as JSON-ready values, already cached by `state`
    read_points(name, minutes)  as History.points for the present; ValueError for a bad name or number
    switch(id, on, confirmed) as services.switch_service, with its errors
    save_idea(text)           as IdeaBox.save, with its errors
    hosts                     from guard.allowed_hosts
    """

    read_state: Callable[[], dict[str, Any]]
    read_points: Callable[[str, int], list[tuple[datetime, float | None]]]
    switch: Callable[[str, bool, bool], ServiceState]
    save_idea: Callable[[str], Idea]
    panel: Path
    hosts: frozenset[str]


@dataclass(frozen=True)
class Answer:
    """An HTTP answer. `headers` come in addition to SECURITY_HEADERS, Content-Type and Content-Length."""

    status: int
    content_type: str
    body: bytes
    headers: tuple[tuple[str, str], ...] = ()


def answer(
    deck: Deck, method: str, target: str, headers: Mapping[str, str], read_body: Callable[[int], bytes]
) -> Answer:
    """Answer one request. Never raises: whatever goes wrong becomes a JSON answer {"error": "..."}.

    `target` is the request's path with its query, still percent-encoded. `headers` are as `check_request` wants
    them; it comes first, and when it refuses, its status and error are the answer. `read_body(size)` returns the next
    `size` bytes of the body, or fewer when the client stopped sending. It is called at most once, with Content-Length,
    and only for a POST to one of the two paths below that take one.

      GET /api/state               200, `read_state()`
      GET /api/history?metric=NAME&minutes=N
                                   200, {"metric": NAME, "points": [[iso time, number or null], ...]}
                                   `minutes` is DEFAULT_MINUTES when absent. 400 when `metric` is absent, `minutes` is
                                   not a whole number, or `read_points` raises ValueError
      GET anything not under /api/ a file of the panel, see `panel_file`
      POST /api/services/ID        body {"on": true or false, "confirmed": true or false}, `confirmed` false when
                                   absent. 200 with the ServiceState. UnknownService 404, NotConfirmed 409,
                                   SwitchRefused or SourceError 502, with the text of the error
      POST /api/ideas              body {"text": "..."}. 201 with the Idea. IdeaError 400, with its text

    ID is percent-decoded. For both POSTs the answer is 400 when the body is shorter than announced, is not UTF-8
    JSON, is not an object, or has a field that is absent or of another type (1 is not true); other fields are
    ignored.

    HEAD is answered exactly as GET, with the body in the Answer; the server leaves it out when sending. A path that
    exists for another method is 405 with an "Allow" header, "POST" or "GET, HEAD"; every other path is 404. A
    TimeoutError from `read_body` is 408. Any other exception is a mistake in the program or a full disk: it is logged
    with its traceback, and the answer is 500 with "internal error, see the log of the service" and nothing more.

    JSON answers have JSON_TYPE, "Cache-Control: no-store", and only ASCII characters, others written as \\u escapes:
    text from outside can hold half of a surrogate pair, which cannot be sent as UTF-8.
    """
    raise NotImplementedError


def panel_file(folder: Path, path: str) -> Answer:
    """The file of the panel at the percent-encoded URL path `path`; "/" is "index.html".

    404, with a JSON error, for everything that is not a regular file inside `folder` once ".." and symbolic links have
    been followed, for any path with a part that starts with a dot, and for a path that cannot be a file name at all
    (a zero byte, a name that is longer than the disk allows). A 404 looks the same whether or not something exists outside `folder`.

    The type comes from CONTENT_TYPES. Fonts (".woff2") have "Cache-Control: max-age=31536000, immutable", all other
    files "Cache-Control: no-cache", so that a new version of the panel is seen at the next reload.
    """
    raise NotImplementedError


def make_server(deck: Deck, port: int) -> ThreadingHTTPServer:
    """A server on ADDRESS and `port` (0 for any free one) that sends what `answer` returns. The caller runs
    `serve_forever` and closes it.

    Every request has its own thread, which does not keep the program alive. Every answer has SECURITY_HEADERS,
    Content-Type, Content-Length and the Answer's own headers. The answer to a HEAD has the same headers as the GET,
    with its Content-Length, and no body. The connection is closed after each answer.

    Header names are lower-cased and repeated headers joined with ", " before `answer` sees them. All methods reach
    `answer`, PUT and DELETE too. What Python's server refuses by itself, such as a request line it cannot read, is
    also answered in JSON with SECURITY_HEADERS. A client that sends nothing for SOCKET_TIMEOUT_SECONDS (the `timeout`
    of the handler class) is dropped, and one that goes away early leaves no traceback. Requests are logged at the
    level DEBUG, and the "Server" header names no version of Python.
    """
    raise NotImplementedError
