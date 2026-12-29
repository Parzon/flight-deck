"""HTTP: serve the panel's files, /api/state, /api/history, the switches and the idea box.

`answer` decides everything and knows nothing about sockets. `make_server` puts it behind Python's own HTTP server,
on 127.0.0.1 only. See docs/state.md for the requests and answers.
"""

import json
import logging
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import parse_qsl, unquote, urlsplit

from flight_deck.guard import check_request
from flight_deck.ideas import Idea, IdeaError
from flight_deck.orchestrator import Orchestrator
from flight_deck.reading import SourceError, iso_time, to_json
from flight_deck.services import NotConfirmed, ServiceState, SwitchRefused, UnknownService
from flight_deck.talk_routes import allowed_methods, answer_talks, is_talk_path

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
    orchestrator              answers the owner; None when there is none
    consequences              by service id: what the owner loses when it is off, for those that ask a third time
    """

    read_state: Callable[[], dict[str, Any]]
    read_points: Callable[[str, int], list[tuple[datetime, float | None]]]
    switch: Callable[[str, bool, bool], ServiceState]
    save_idea: Callable[[str], Idea]
    panel: Path
    hosts: frozenset[str]
    orchestrator: Orchestrator | None = None
    consequences: Mapping[str, str] = field(default_factory=dict)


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
    and only for a POST to a path below that takes one.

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
      /api/talks and below         see `talk_routes.answer_talks`

    ID is percent-decoded. For every POST the answer is 400 when the body is shorter than announced, is not UTF-8
    JSON, is not an object, or has a field that is absent or of another type (1 is not true); other fields are
    ignored.

    HEAD is answered exactly as GET, with the body in the Answer; the server leaves it out when sending. A path that
    exists for another method is 405 with an "Allow" header, "POST" or "GET, HEAD"; every other path is 404. A
    TimeoutError from `read_body` is 408. Any other exception is a mistake in the program or a full disk: it is logged
    with its traceback, and the answer is 500 with "internal error, see the log of the service" and nothing more.

    JSON answers have JSON_TYPE, "Cache-Control: no-store", and only ASCII characters, others written as \\u escapes:
    text from outside can hold half of a surrogate pair, which cannot be sent as UTF-8.
    """
    try:
        return _answer(deck, method, target, headers, read_body)
    except Exception:
        log.exception("unexpected error while answering a request")
        return _error_answer(500, "internal error, see the log of the service")


def _answer(
    deck: Deck, method: str, target: str, headers: Mapping[str, str], read_body: Callable[[int], bytes]
) -> Answer:
    split = urlsplit(target)
    refusal = check_request(method, headers, deck.hosts)
    if refusal is not None:
        return _refusal_answer(refusal.status, refusal.error, split.path)
    return _route(deck, method, split.path, split.query, headers, read_body)


def _refusal_answer(status: int, error: str, path: str) -> Answer:
    if status != 405:
        return _error_answer(status, error)
    allow = _allow_for_path(path)
    if allow is None:
        return _error_answer(status, error)
    return _error_answer(status, error, headers=(("Allow", allow),))


def _allow_for_path(path: str) -> str | None:
    if path in ("/api/state", "/api/history"):
        return "GET, HEAD"
    if path == "/api/ideas" or _is_service_path(path):
        return "POST"
    if is_talk_path(path):
        return allowed_methods(path)
    if _is_api_path(path):
        return None
    return "GET, HEAD"


def _is_api_path(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def _is_service_path(path: str) -> bool:
    return path.startswith("/api/services/") and len(path) > len("/api/services/")


def _route(
    deck: Deck,
    method: str,
    path: str,
    query: str,
    headers: Mapping[str, str],
    read_body: Callable[[int], bytes],
) -> Answer:
    if path == "/api/state":
        return _state_route(deck, method)
    if path == "/api/history":
        return _history_route(deck, method, query)
    if _is_api_path(path):
        return _change_route(deck, method, path, headers, read_body)
    return _panel_route(deck, method, path)


def _change_route(
    deck: Deck, method: str, path: str, headers: Mapping[str, str], read_body: Callable[[int], bytes]
) -> Answer:
    if path == "/api/ideas":
        return _idea_route(deck, method, headers, read_body)
    if is_talk_path(path):
        return _talk_route(deck, method, path, headers, read_body)
    if _is_service_path(path):
        return _service_route(deck, method, path, headers, read_body)
    return _error_answer(404, "not found")


def _state_route(deck: Deck, method: str) -> Answer:
    if method in ("GET", "HEAD"):
        return _json_answer(200, deck.read_state())
    return _method_not_allowed("GET, HEAD")


def _history_route(deck: Deck, method: str, query: str) -> Answer:
    if method in ("GET", "HEAD"):
        return _history_answer(deck, query)
    return _method_not_allowed("GET, HEAD")


def _idea_route(
    deck: Deck, method: str, headers: Mapping[str, str], read_body: Callable[[int], bytes]
) -> Answer:
    if method == "POST":
        return _idea_answer(deck, headers, read_body)
    return _method_not_allowed("POST")


def _service_route(
    deck: Deck, method: str, path: str, headers: Mapping[str, str], read_body: Callable[[int], bytes]
) -> Answer:
    if method == "POST":
        return _service_answer(deck, path, headers, read_body)
    return _method_not_allowed("POST")


class _BadBodyError(Exception):
    """The body of a request cannot be used; `answer` says so to the client."""

    def __init__(self, answer: Answer) -> None:
        super().__init__(answer.status)
        self.answer = answer


def _talk_route(
    deck: Deck, method: str, path: str, headers: Mapping[str, str], read_body: Callable[[int], bytes]
) -> Answer:
    def read_json() -> dict[str, Any]:
        parsed, error = _post_body(headers, read_body)
        if parsed is None:
            raise _BadBodyError(error or _error_answer(400, "body is not a JSON object"))
        return parsed

    try:
        result = answer_talks(deck.orchestrator, method, path, read_json)
    except _BadBodyError as bad:
        return bad.answer
    return _json_answer(result.status, result.value, (("Allow", result.allow),) if result.allow else ())


def _panel_route(deck: Deck, method: str, path: str) -> Answer:
    if method in ("GET", "HEAD"):
        return panel_file(deck.panel, path)
    return _method_not_allowed("GET, HEAD")


def _method_not_allowed(allow: str) -> Answer:
    return _error_answer(405, "method not allowed", headers=(("Allow", allow),))


def _json_answer(status: int, value: Any, headers: tuple[tuple[str, str], ...] = ()) -> Answer:
    return Answer(status, JSON_TYPE, _json_bytes(value), (("Cache-Control", "no-store"), *headers))


def _error_answer(status: int, message: str, headers: tuple[tuple[str, str], ...] = ()) -> Answer:
    return _json_answer(status, {"error": message}, headers)


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=True).encode("utf-8")


def _first_query_values(query: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for key, value in parse_qsl(query, keep_blank_values=True):
        values.setdefault(key, value)
    return values


def _parse_minutes(value: str) -> int:
    digits = value[1:] if value.startswith("-") else value
    if not digits or not all("0" <= char <= "9" for char in digits):
        raise ValueError("minutes is not a whole number")
    return int(value)


def _history_answer(deck: Deck, query: str) -> Answer:
    values = _first_query_values(query)
    if "metric" not in values:
        return _error_answer(400, "metric is required")
    metric = values["metric"]
    if "minutes" in values:
        try:
            minutes = _parse_minutes(values["minutes"])
        except ValueError:
            return _error_answer(400, "minutes is not a whole number")
    else:
        minutes = DEFAULT_MINUTES
    try:
        points = deck.read_points(metric, minutes)
    except ValueError as error:
        return _error_answer(400, str(error))
    return _json_answer(200, {"metric": metric, "points": [[iso_time(at), number] for at, number in points]})


def _content_length(headers: Mapping[str, str]) -> int:
    return int(headers.get("content-length", "0").lstrip("0") or "0")


def _post_body(
    headers: Mapping[str, str], read_body: Callable[[int], bytes]
) -> tuple[dict[str, Any] | None, Answer | None]:
    size = _content_length(headers)
    try:
        raw = read_body(size)
    except TimeoutError:
        return None, _error_answer(408, "request timed out")
    if len(raw) < size:
        return None, _error_answer(400, "body is shorter than Content-Length")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, _error_answer(400, "body is not UTF-8 JSON")
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError):
        return None, _error_answer(400, "body is not JSON")
    if not isinstance(parsed, dict):
        return None, _error_answer(400, "body is not a JSON object")
    return parsed, None


def _service_answer(
    deck: Deck, path: str, headers: Mapping[str, str], read_body: Callable[[int], bytes]
) -> Answer:
    parsed, error = _post_body(headers, read_body)
    if error is not None:
        return error
    if parsed is None or "on" not in parsed or not isinstance(parsed["on"], bool):
        return _error_answer(400, "on must be true or false")
    for key in ("confirmed", "understood"):
        if not isinstance(parsed.get(key, False), bool):
            return _error_answer(400, f"{key} must be true or false")
    confirmed = parsed.get("confirmed", False)
    service_id = unquote(path[len("/api/services/") :])
    consequence = deck.consequences.get(service_id)
    if consequence and confirmed and not parsed["on"] and not parsed.get("understood", False):
        return _json_answer(409, {"error": consequence, "needs": "understood"})
    return _switch_answer(deck, service_id, parsed["on"], confirmed)


def _switch_answer(deck: Deck, service_id: str, on: bool, confirmed: bool) -> Answer:
    try:
        state = deck.switch(service_id, on, confirmed)
    except UnknownService as error:
        return _error_answer(404, str(error))
    except NotConfirmed as error:
        return _error_answer(409, str(error))
    except (SwitchRefused, SourceError) as error:
        return _error_answer(502, str(error))
    return _json_answer(200, to_json(state))


def _idea_answer(deck: Deck, headers: Mapping[str, str], read_body: Callable[[int], bytes]) -> Answer:
    parsed, error = _post_body(headers, read_body)
    if error is not None:
        return error
    if parsed is None or "text" not in parsed or not isinstance(parsed["text"], str):
        return _error_answer(400, "text must be a string")
    try:
        idea = deck.save_idea(parsed["text"])
    except IdeaError as error:
        return _error_answer(400, str(error))
    return _json_answer(201, to_json(idea))


def panel_file(folder: Path, path: str) -> Answer:
    """The file of the panel at the percent-encoded URL path `path`; "/" is "index.html".

    404, with a JSON error, for everything that is not a regular file inside `folder` once ".." and symbolic links have
    been followed, for any path with a part that starts with a dot, and for a path that cannot be a file name at all
    (a zero byte, a name that is longer than the disk allows). A 404 looks the same whether or not something exists outside `folder`.

    The type comes from CONTENT_TYPES. Fonts (".woff2") have "Cache-Control: max-age=31536000, immutable", all other
    files "Cache-Control: no-cache", so that a new version of the panel is seen at the next reload.
    """
    decoded = unquote(path)
    if "\x00" in decoded:
        return _error_answer(404, "not found")
    parts = [part for part in decoded.split("/") if part]
    if not _parts_are_clean(parts):
        return _error_answer(404, "not found")
    if not parts:
        parts = ["index.html"]
    candidate = _resolved_candidate(folder, parts)
    if candidate is None:
        return _error_answer(404, "not found")
    body = _read_regular_file(candidate)
    if body is None:
        return _error_answer(404, "not found")
    return _file_answer(candidate, body)


def _parts_are_clean(parts: list[str]) -> bool:
    for part in parts:
        if part.startswith("."):
            return False
        try:
            if len(part.encode("utf-8")) > 255:
                return False
        except UnicodeEncodeError:
            return False
    return True


def _resolved_candidate(folder: Path, parts: list[str]) -> Path | None:
    try:
        root = folder.resolve()
        candidate = root.joinpath(*parts).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if not candidate.is_relative_to(root):
        return None
    return candidate


def _read_regular_file(candidate: Path) -> bytes | None:
    try:
        if not candidate.is_file():
            return None
        return candidate.read_bytes()
    except OSError:
        return None


def _file_answer(candidate: Path, body: bytes) -> Answer:
    suffix = candidate.suffix.lower()
    content_type = CONTENT_TYPES.get(suffix, "application/octet-stream")
    cache = "max-age=31536000, immutable" if suffix == ".woff2" else "no-cache"
    return Answer(200, content_type, body, (("Cache-Control", cache),))


class _Handler(BaseHTTPRequestHandler):
    deck: ClassVar[Deck]
    timeout = SOCKET_TIMEOUT_SECONDS

    def version_string(self) -> str:
        return "flight-deck"

    def log_message(self, format: str, *args: Any) -> None:
        log.debug(format, *args)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        try:
            if getattr(self, "request_version", None) == "HTTP/0.9":
                self.request_version = "HTTP/1.0"
            short_message = self.responses.get(code, ("error", "error"))[0]
            body = _json_bytes({"error": message if message else short_message})
            self.close_connection = True
            self.send_response(code)
            for header_name, header_value in SECURITY_HEADERS:
                self.send_header(header_name, header_value)
            self.send_header("Content-Type", JSON_TYPE)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if getattr(self, "command", None) != "HEAD":
                self.wfile.write(body)
        except (ConnectionError, TimeoutError):
            return

    def do_GET(self) -> None:
        self._handle()

    def do_HEAD(self) -> None:
        self._handle()

    def do_POST(self) -> None:
        self._handle()

    def do_PUT(self) -> None:
        self._handle()

    def do_DELETE(self) -> None:
        self._handle()

    def do_PATCH(self) -> None:
        self._handle()

    def do_OPTIONS(self) -> None:
        self._handle()

    def do_TRACE(self) -> None:
        self._handle()

    def _handle(self) -> None:
        result = answer(self.deck, self.command, self.path, self._request_headers(), self._read_body)
        self._send_answer(result)

    def _request_headers(self) -> dict[str, str]:
        names: list[str] = []
        for raw_name, _value in self.headers.items():
            lowered = raw_name.lower()
            if lowered not in names:
                names.append(lowered)
        headers: dict[str, str] = {}
        for name in names:
            values = self.headers.get_all(name)
            if values:
                headers[name] = ", ".join(str(value) for value in values)
        return headers

    def _read_body(self, size: int) -> bytes:
        return self.rfile.read(size)

    def _send_answer(self, result: Answer) -> None:
        try:
            self.close_connection = True
            self.send_response(result.status)
            for header_name, header_value in SECURITY_HEADERS:
                self.send_header(header_name, header_value)
            self.send_header("Content-Type", result.content_type)
            self.send_header("Content-Length", str(len(result.body)))
            for header_name, header_value in result.headers:
                self.send_header(header_name, header_value)
            self.end_headers()
            if self.command != "HEAD" and result.body:
                self.wfile.write(result.body)
        except (ConnectionError, TimeoutError):
            return


class _DeckServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            log.debug("client went away", exc_info=True)
            return
        super().handle_error(request, client_address)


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

    handler_deck = deck

    class Handler(_Handler):
        deck = handler_deck

    return _DeckServer((ADDRESS, port), Handler)
