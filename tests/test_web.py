import http.client
import json
import threading
from datetime import UTC, datetime

import pytest

from flight_deck.guard import allowed_hosts
from flight_deck.ideas import Idea, IdeaError
from flight_deck.services import NotConfirmed, ServiceState, SwitchRefused, UnknownService
from flight_deck.web import SECURITY_HEADERS, Deck, answer, make_server, panel_file

AT = datetime(2026, 12, 29, 0, 30, tzinfo=UTC)
SERVICE = ServiceState("model", "Language model", "Answers.", "Model", "starting", False, AT, None, None)
GET = {"host": "127.0.0.1:9940"}


class Parts:
    """Plays the rest of the program and remembers what it was asked for."""

    def __init__(self):
        self.asked = []
        self.error = None

    def _note(self, *asked):
        self.asked.append(asked)
        if self.error:
            raise self.error

    def points(self, metric, minutes):
        self._note(metric, minutes)
        return [(AT, 1.5), (AT, None)]

    def switch(self, service_id, on, confirmed):
        self._note(service_id, on, confirmed)
        return SERVICE

    def save(self, text):
        self._note(text)
        return Idea("20261229-003000-2cf24dba", text, AT, "open")


@pytest.fixture
def parts():
    return Parts()


@pytest.fixture
def deck(parts, tmp_path):
    panel = tmp_path / "web"
    (panel / "fonts").mkdir(parents=True)
    (panel / "index.html").write_text("<!doctype html><title>डेक</title>", encoding="utf-8")
    (panel / "app.js").write_text("start();")
    (panel / "fonts" / "B612-400.woff2").write_bytes(b"wOF2\x00\x01")
    (tmp_path / "secret.txt").write_text("secret")
    return Deck(
        read_state=lambda: {"now": "2026-12-29T00:30:00Z", "version": "0.1.0"},
        read_points=parts.points,
        switch=parts.switch,
        save_idea=parts.save,
        panel=panel,
        hosts=allowed_hosts(9940, []),
    )


def get(deck, target, method="GET"):
    return answer(deck, method, target, GET, lambda size: b"")


def post(deck, target, value, **changes):
    body = value if isinstance(value, bytes) else json.dumps(value).encode()
    headers = {
        **GET,
        "origin": "http://127.0.0.1:9940",
        "x-flight-deck": "1",
        "content-type": "application/json",
        "content-length": str(len(body)),
        **changes,
    }
    return answer(deck, "POST", target, headers, lambda size: body[:size])


def test_the_state(deck):
    reply = get(deck, "/api/state")
    assert (reply.status, reply.content_type) == (200, "application/json; charset=utf-8")
    assert json.loads(reply.body)["version"] == "0.1.0"
    assert ("Cache-Control", "no-store") in reply.headers


def test_the_history(deck, parts):
    reply = get(deck, "/api/history?metric=gpu.power_watts&minutes=180")
    assert json.loads(reply.body) == {
        "metric": "gpu.power_watts",
        "points": [["2026-12-29T00:30:00Z", 1.5], ["2026-12-29T00:30:00Z", None]],
    }
    get(deck, "/api/history?metric=host.load_1m")
    assert parts.asked == [("gpu.power_watts", 180), ("host.load_1m", 60)]


def test_a_history_that_does_not_exist(deck, parts):
    parts.error = ValueError("unknown metric: x")
    reply = get(deck, "/api/history?metric=x")
    assert (reply.status, json.loads(reply.body)) == (400, {"error": "unknown metric: x"})
    assert get(deck, "/api/history").status == 400


def test_the_files_of_the_panel(deck):
    index = get(deck, "/")
    assert (index.status, index.content_type) == (200, "text/html; charset=utf-8")
    assert "डेक" in index.body.decode()
    assert get(deck, "/app.js?v=2").content_type == "text/javascript; charset=utf-8"
    font = get(deck, "/fonts/B612-400.woff2")
    assert (font.content_type, font.body) == ("font/woff2", b"wOF2\x00\x01")


@pytest.mark.parametrize(
    "path", ["/../secret.txt", "/%2e%2e/secret.txt", "/fonts/../../secret.txt", "/fonts", "/no.js"]
)
def test_nothing_outside_the_panel_is_served(deck, path):
    reply = panel_file(deck.panel, path)
    assert reply.status == 404
    assert json.loads(reply.body)["error"]


def test_switching_a_service(deck, parts):
    reply = post(deck, "/api/services/model", {"on": True})
    assert reply.status == 200
    assert json.loads(reply.body)["state"] == "starting"
    post(deck, "/api/services/model", {"on": False, "confirmed": True})
    assert parts.asked == [("model", True, False), ("model", False, True)]


@pytest.mark.parametrize(
    ("error", "status"),
    [(UnknownService("no such id"), 404), (NotConfirmed("confirm it"), 409), (SwitchRefused("no"), 502)],
)
def test_why_a_service_was_not_switched(deck, parts, error, status):
    parts.error = error
    reply = post(deck, "/api/services/model", {"on": False})
    assert (reply.status, json.loads(reply.body)) == (status, {"error": str(error)})


def test_saving_an_idea(deck, parts):
    reply = post(deck, "/api/ideas", {"text": "एक दीपक"})
    assert (reply.status, json.loads(reply.body)["text"]) == (201, "एक दीपक")
    parts.error = IdeaError("an idea needs some text")
    assert post(deck, "/api/ideas", {"text": ""}).status == 400


@pytest.mark.parametrize("body", [b"", b"{", b"[]", b'{"on": 1}', b'{"on": "yes"}', b"{}"])
def test_a_body_that_makes_no_sense(deck, parts, body):
    assert post(deck, "/api/services/model", body).status == 400
    assert parts.asked == []


def test_a_request_from_another_page_changes_nothing(deck, parts):
    assert post(deck, "/api/services/model", {"on": False}, origin="http://evil.example").status == 403
    assert parts.asked == []


def test_a_mistake_in_the_program_is_logged_and_not_shown(deck, parts, caplog):
    parts.error = RuntimeError("password=hunter2")
    reply = get(deck, "/api/history?metric=gpu.power_watts")
    assert reply.status == 500
    assert b"hunter2" not in reply.body
    assert "Traceback" in caplog.text


def test_the_real_server(deck):
    server = make_server(deck, 0)
    assert server.server_address[0] == "127.0.0.1"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for method in ("GET", "HEAD"):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            connection.request(method, "/app.js", headers={"Host": "127.0.0.1:9940"})
            reply = connection.getresponse()
            assert (reply.status, reply.getheader("Content-Length")) == (200, "8")
            assert reply.read() == (b"start();" if method == "GET" else b"")
            assert {name: reply.getheader(name) for name, _ in SECURITY_HEADERS} == dict(SECURITY_HEADERS)
            connection.close()
    finally:
        server.shutdown()
        server.server_close()
