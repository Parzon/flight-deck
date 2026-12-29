import json
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest
from test_orchestrator import build, settled  # noqa: F401

from flight_deck.talk_routes import answer_talks
from flight_deck.web import Deck, make_server

ID = "20261229-040000-01234567"


@pytest.fixture
def call(build):  # noqa: F811
    orchestrator, _, _ = build("Which room?", "The brief.")
    servers = []

    def serve(with_orchestrator=True):
        deck = Deck(
            dict,
            lambda *a: [],
            None,
            None,
            Path("/nowhere"),
            frozenset({"deck"}),
            orchestrator if with_orchestrator else None,
        )
        server = make_server(deck, 0)
        servers.append(server)
        Thread(target=server.serve_forever, daemon=True).start()

        def send(method, path, body=None, **headers):
            link = HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            own = {
                "Host": "deck",
                "Origin": "http://deck",
                "X-Flight-Deck": "1",
                "Content-Type": "application/json",
                **headers,
            }
            link.request(method, path, None if body is None else json.dumps(body), own)
            answer = link.getresponse()
            return answer.status, json.loads(answer.read() or "null"), answer.headers

        send.settled = lambda talk_id: settled(orchestrator, talk_id)
        return send

    yield serve
    for server in servers:
        server.shutdown(), server.server_close()


def test_a_whole_talk_over_http(call):
    send = call()
    status, talk, _ = send("POST", "/api/talks", {"text": "a lamp"})
    assert status == 201 and talk["messages"][0]["text"] == "a lamp"
    send.settled(talk["id"])
    status, talk, _ = send("GET", f"/api/talks/{talk['id']}")
    assert status == 200 and talk["messages"][1]["text"] == "Which room?" and talk["live"] is None
    assert send("POST", f"/api/talks/{talk['id']}/brief", {})[0] == 200
    assert send.settled(talk["id"]).brief == "The brief."
    status, both, _ = send("POST", f"/api/talks/{talk['id']}/idea", {"text": "The brief."})
    assert status == 201 and both["talk"]["state"] == "sent" and both["idea"]["status"] == "open"
    assert send("GET", "/api/talks")[1]["talks"][0]["state"] == "sent"
    assert send("POST", f"/api/talks/{talk['id']}", {"text": "more"})[0] == 400


@pytest.mark.parametrize(
    "method, path, body, status",
    [
        ("GET", f"/api/talks/{ID}", None, 404),
        ("POST", f"/api/talks/{ID}", {"text": "x"}, 404),
        ("GET", "/api/talks/..%2f..%2fetc", None, 404),
        ("GET", f"/api/talks/{ID}/brief", None, 405),
        ("POST", f"/api/talks/{ID}/other", {}, 404),
        ("POST", "/api/talks", {"text": 5}, 400),
        ("POST", "/api/talks", {}, 400),
        ("POST", "/api/talks", [], 400),
    ],
)
def test_refusals(call, method, path, body, status):
    answer = call()(method, path, body)
    assert answer[0] == status and answer[1]["error"]


def test_another_site_cannot_talk(call):
    assert call()("POST", "/api/talks", {"text": "x"}, Origin="http://evil")[0] == 403


def test_without_an_orchestrator(call):
    send = call(with_orchestrator=False)
    assert send("GET", "/api/talks")[1] == {"enabled": False, "talks": []}
    assert send("POST", "/api/talks", {"text": "x"})[0] == 404


def test_a_body_is_read_only_when_it_is_needed():
    assert answer_talks(None, "GET", "/api/talks/x/brief", lambda: 1 / 0).allow == "POST"
