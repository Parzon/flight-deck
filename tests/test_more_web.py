import json
import socket
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

import flight_deck.web as web
from flight_deck.guard import allowed_hosts
from flight_deck.ideas import Idea
from flight_deck.reading import SourceError
from flight_deck.services import ServiceState
from flight_deck.web import SECURITY_HEADERS, Deck, answer, make_server, panel_file

AT = datetime(2027, 1, 2, 5, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
HOST = "deck.test"
CHANGE = {"host": HOST, "origin": f"https://{HOST}", "x-flight-deck": "1", "content-type": "application/json"}


def fail(*_):
    raise AssertionError("must not be called")


def make(tmp_path, **parts):
    panel = tmp_path / "panel"
    panel.mkdir(exist_ok=True)
    settings = {
        "read_state": fail,
        "read_points": fail,
        "switch": fail,
        "save_idea": fail,
        "panel": panel,
        "hosts": allowed_hosts(1, [HOST]),
        **parts,
    }
    return Deck(**settings)


def get(deck, target, method="GET", host=HOST):
    return answer(deck, method, target, {"host": host}, fail)


def post(deck, target, body, read=None, **changes):
    headers = {**CHANGE, "content-length": str(len(body)), **changes}
    return answer(deck, "POST", target, headers, read or (lambda size: body[:size]))


def error(reply):
    assert reply.content_type == web.JSON_TYPE
    [(key, text)] = json.loads(reply.body).items()
    assert key == "error"
    return text


def test_the_guard_comes_before_everything(tmp_path):
    deck = make(tmp_path)
    assert get(deck, "/api/state", host="evil.example").status == 403
    assert answer(deck, "DELETE", "/nothing", {"host": HOST}, fail).status == 405
    assert post(deck, "/nothing", b"{}", read=fail, origin="null").status == 403
    assert post(deck, "/api/ideas", b"{}", read=fail, **{"content-length": "70000"}).status == 413


@pytest.mark.parametrize(
    ("method", "path", "status", "allow"),
    [
        ("POST", "/api/state", 405, "GET, HEAD"),
        ("POST", "/api/history", 405, "GET, HEAD"),
        ("POST", "/app.js", 405, "GET, HEAD"),
        ("GET", "/api/ideas", 405, "POST"),
        ("HEAD", "/api/services/model", 405, "POST"),
        ("GET", "/api/", 404, None),
        ("GET", "/api/state/", 404, None),
        ("POST", "/api/nothing", 404, None),
        ("GET", "/api/states", 404, None),
    ],
)
def test_wrong_methods_and_addresses(tmp_path, method, path, status, allow):
    (tmp_path / "panel").mkdir()
    (tmp_path / "panel" / "app.js").write_text("x")
    deck = make(tmp_path)
    reply = post(deck, path, b"{}", read=fail) if method == "POST" else get(deck, path, method)
    assert (reply.status, dict(reply.headers).get("Allow")) == (status, allow)
    assert error(reply)


def test_text_that_cannot_be_sent_as_utf8(tmp_path):
    value = {"news": "half \ud83d", "title": "<b>é</b>"}
    reply = get(make(tmp_path, read_state=lambda: value), "/api/state")
    assert reply.status == 200
    assert reply.body.isascii()
    assert json.loads(reply.body) == value


def test_head_carries_the_same_answer(tmp_path):
    deck = make(tmp_path, read_state=lambda: {"a": 1})
    assert get(deck, "/api/state", "HEAD") == get(deck, "/api/state")


@pytest.mark.parametrize(
    "query", ["", "minutes=5", "metric=&minutes=5", "metric=a&minutes=ten", "metric=a&minutes=1.5"]
)
def test_queries_that_make_no_sense(tmp_path, query):
    def points(metric, minutes):
        raise ValueError(f"unknown metric: {metric}")

    assert get(make(tmp_path, read_points=points), f"/api/history?{query}").status == 400


def test_history_values_are_decoded_and_times_are_utc(tmp_path):
    asked = []

    def points(metric, minutes):
        asked.append((metric, minutes))
        return [(AT, 0.0)]

    reply = get(make(tmp_path, read_points=points), "/api/history?minutes=1440&metric=host%2Eload_1m&x=1")
    assert asked == [("host.load_1m", 1440)]
    assert json.loads(reply.body) == {"metric": "host.load_1m", "points": [["2027-01-02T00:00:00Z", 0.0]]}


@pytest.mark.parametrize(
    ("name", "content_type", "cache"),
    [
        ("a.css", "text/css; charset=utf-8", "no-cache"),
        ("a.svg", "image/svg+xml", "no-cache"),
        ("A.PNG", "image/png", "no-cache"),
        ("deck.webmanifest", "application/manifest+json; charset=utf-8", "no-cache"),
        ("f.woff2", "font/woff2", "max-age=31536000, immutable"),
        ("data", "application/octet-stream", "no-cache"),
        ("with space é.txt", "text/plain; charset=utf-8", "no-cache"),
    ],
)
def test_types_and_caching_of_files(tmp_path, name, content_type, cache):
    deck = make(tmp_path)
    (deck.panel / name).write_bytes(b"\x00\xff\r\n")
    path = {"with space é.txt": "/with%20space%20%C3%A9.txt"}.get(name, f"/{name}")
    reply = get(deck, path)
    assert (reply.status, reply.content_type, reply.body) == (200, content_type, b"\x00\xff\r\n")
    assert dict(reply.headers) == {"Cache-Control": cache}


def test_paths_that_try_to_leave_the_panel(tmp_path):
    deck = make(tmp_path)
    (tmp_path / "panel-secret").mkdir()
    (tmp_path / "panel-secret" / "key").write_text("secret")
    (tmp_path / "key").write_text("secret")
    (deck.panel / ".git").mkdir()
    (deck.panel / ".git" / "config").write_text("secret")
    (deck.panel / ".env").write_text("secret")
    (deck.panel / "link").symlink_to(tmp_path / "key")
    (deck.panel / "folder").symlink_to(tmp_path / "panel-secret")
    (deck.panel / "sub").mkdir()
    for path in (
        "/../panel-secret/key",
        "/..%2fkey",
        "/%2e%2e%2fkey",
        "/sub/..%2f..%2fkey",
        "/link",
        "/folder/key",
        "/.env",
        "/.git/config",
        "/sub/../.env",
        "//key",
        f"/{tmp_path}/key",
        f"//{tmp_path}/key",
        "/%00",
        "/key%00.js",
        "/sub",
        "/sub/",
        "/..",
        "/" + "a" * 3000,
    ):
        reply = get(deck, path)
        assert reply.status == 404, path[:40]
        assert error(reply)


def test_a_link_inside_the_panel_and_a_panel_that_is_itself_a_link(tmp_path):
    deck = make(tmp_path)
    (deck.panel / "real.js").write_text("x")
    (deck.panel / "same.js").symlink_to(deck.panel / "real.js")
    (tmp_path / "alias").symlink_to(deck.panel)
    assert panel_file(deck.panel, "/same.js").status == 200
    assert panel_file(tmp_path / "alias", "/real.js").status == 200


def test_a_panel_without_an_index(tmp_path):
    assert get(make(tmp_path), "/").status == 404


@pytest.mark.parametrize(
    "body",
    [
        b"\xff\xfe",
        b"null",
        b'"text"',
        b"[" * 60_000,
        b'{"text": 5}',
        b'{"text": null}',
        b"{}",
        b'{"text": ["a"]}',
    ],
)
def test_idea_bodies_that_make_no_sense(tmp_path, body):
    reply = post(make(tmp_path), "/api/ideas", body)
    assert reply.status == 400
    assert error(reply)


def test_a_body_that_is_shorter_than_announced(tmp_path):
    reply = post(make(tmp_path), "/api/ideas", b'{"text": "cut"}', **{"content-length": "500"})
    assert reply.status == 400


def test_a_body_that_never_comes(tmp_path):
    def read(size):
        raise TimeoutError("timed out")

    assert post(make(tmp_path), "/api/ideas", b"{}", read=read).status == 408


def test_exactly_the_announced_bytes_are_read(tmp_path):
    sizes = []

    def read(size):
        sizes.append(size)
        return b'{"text": "x", "other": 1}'

    deck = make(tmp_path, save_idea=lambda text: Idea("i", text, AT, "open"))
    reply = post(deck, "/api/ideas", b"", read=read, **{"content-length": "25"})
    assert (reply.status, sizes) == (201, [25])
    assert json.loads(reply.body) == {"id": "i", "text": "x", "at": "2027-01-02T00:00:00Z", "status": "open"}


@pytest.mark.parametrize(
    "fields",
    [
        {"on": None},
        {"on": 0},
        {"on": True, "confirmed": 1},
        {"on": True, "confirmed": None},
        {"confirmed": True},
    ],
)
def test_switch_fields_of_another_type(tmp_path, fields):
    assert post(make(tmp_path), "/api/services/model", json.dumps(fields).encode()).status == 400


def test_the_id_is_decoded_and_state_errors_are_502(tmp_path):
    asked = []

    def switch(service_id, on, confirmed):
        asked.append(service_id)
        raise SourceError("systemctl failed: gone")

    reply = post(make(tmp_path, switch=switch), "/api/services/a%2Fb?x=1", b'{"on": true}')
    assert (reply.status, error(reply), asked) == (502, "systemctl failed: gone", ["a/b"])


def test_a_service_answer_has_all_fields(tmp_path):
    service = ServiceState("t", "T", "P", "G", "on", True, None, AT, None)
    reply = post(make(tmp_path, switch=lambda *_: service), "/api/services/t", b'{"on": true}')
    assert json.loads(reply.body) == {
        "id": "t",
        "title": "T",
        "purpose": "P",
        "group": "G",
        "state": "on",
        "guarded": True,
        "since": None,
        "next_run_at": "2027-01-02T00:00:00Z",
        "note": None,
    }


def test_a_full_disk_is_not_the_visitors_fault(tmp_path, caplog):
    def save(text):
        raise OSError(28, "No space left on /home/owner/ideas")

    reply = post(make(tmp_path, save_idea=save), "/api/ideas", b'{"text": "x"}')
    assert (reply.status, error(reply)) == (500, "internal error, see the log of the service")
    assert "No space left" in caplog.text


@pytest.fixture
def server(tmp_path):
    release = threading.Event()

    def read_state():
        release.wait(5)
        return {"slow": True}

    deck = make(tmp_path, read_state=read_state)
    (deck.panel / "a.txt").write_text("hello")
    server = make_server(deck, 0)
    server.release = release
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    release.set()
    server.shutdown()
    server.server_close()


def talk(server, text, half_close=False):
    """Send raw bytes and return (status line, headers, body) after the server has closed the connection."""
    with socket.create_connection(("127.0.0.1", server.server_port), timeout=8) as client:
        client.sendall(text)
        if half_close:
            client.shutdown(socket.SHUT_WR)
        received = b""
        while block := client.recv(65536):
            received += block
    head, _, body = received.partition(b"\r\n\r\n")
    first, *lines = head.decode("latin-1").split("\r\n")
    return (
        first,
        {name.lower(): value.strip() for name, _, value in (line.partition(":") for line in lines)},
        body,
    )


def has_security_headers(headers):
    return all(headers.get(name.lower()) == value for name, value in SECURITY_HEADERS)


def test_a_policy_without_anything_inline_or_foreign():
    policy = dict(SECURITY_HEADERS)["Content-Security-Policy"]
    assert "'self'" in policy
    assert "unsafe" not in policy
    assert "http" not in policy


def test_the_server_line_and_the_connection(server):
    first, headers, body = talk(server, b"GET /a.txt HTTP/1.1\r\nHost: deck.test\r\n\r\n")
    assert first.split(" ")[1] == "200"
    assert (headers["content-length"], body) == ("5", b"hello")
    assert "Python" not in headers.get("server", "")
    assert has_security_headers(headers)


def test_two_host_headers_are_refused(server):
    first, headers, _ = talk(server, b"GET /a.txt HTTP/1.1\r\nHost: deck.test\r\nHost: deck.test\r\n\r\n")
    assert first.split(" ")[1] == "403"
    assert has_security_headers(headers)


@pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH", "OPTIONS"])
def test_other_methods_are_answered_in_json(server, method):
    first, headers, body = talk(server, f"{method} /a.txt HTTP/1.1\r\nHost: deck.test\r\n\r\n".encode())
    assert first.split(" ")[1] == "405"
    assert json.loads(body)["error"]
    assert has_security_headers(headers)


@pytest.mark.parametrize("request_line", [b"BREW /pot HTTP/1.1", b"nonsense", b"GET / HTTP/9.9"])
def test_what_python_refuses_is_json_too(server, request_line):
    received = talk(server, request_line + b"\r\nHost: deck.test\r\n\r\n")
    text = b" ".join([received[0].encode(), received[2]])
    assert b"<html" not in text.lower()
    assert b'"error"' in text or b'"error"' in received[0].encode()


def test_a_head_has_no_body(server):
    first, headers, body = talk(server, b"HEAD /missing HTTP/1.1\r\nHost: deck.test\r\n\r\n")
    assert first.split(" ")[1] == "404"
    assert int(headers["content-length"]) > 0
    assert body == b""


def test_a_huge_body_is_refused_before_it_is_sent(server):
    lines = [
        "POST /api/ideas HTTP/1.1",
        *(f"{name}: {value}" for name, value in CHANGE.items()),
        "Content-Length: 10000000",
    ]
    first, _, body = talk(server, ("\r\n".join(lines) + "\r\n\r\n").encode())
    assert first.split(" ")[1] == "413"
    assert json.loads(body)["error"]


def test_a_client_that_stops_in_the_middle_of_a_body(server):
    lines = [
        "POST /api/ideas HTTP/1.1",
        *(f"{name}: {value}" for name, value in CHANGE.items()),
        "Content-Length: 50",
    ]
    first, _, _ = talk(server, ("\r\n".join(lines) + '\r\n\r\n{"te').encode(), half_close=True)
    assert first.split(" ")[1] == "400"


def test_a_slow_request_does_not_hold_up_the_others(server):
    slow = threading.Thread(target=talk, args=(server, b"GET /api/state HTTP/1.1\r\nHost: deck.test\r\n\r\n"))
    slow.start()
    began = time.monotonic()
    assert talk(server, b"GET /a.txt HTTP/1.1\r\nHost: deck.test\r\n\r\n")[2] == b"hello"
    assert time.monotonic() - began < 2
    server.release.set()
    slow.join(5)


def test_a_client_that_goes_away_leaves_no_traceback(server, capfd):
    for _ in range(3):
        client = socket.create_connection(("127.0.0.1", server.server_port), timeout=5)
        client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")
        client.sendall(b"GET /api/state HTTP/1.1\r\nHost: deck.test\r\n\r\n")
        time.sleep(0.05)
        client.close()
    server.release.set()
    time.sleep(0.2)
    assert "Traceback" not in capfd.readouterr().err


def test_a_silent_client_is_dropped(tmp_path, monkeypatch):
    assert web.SOCKET_TIMEOUT_SECONDS == 10
    deck = make(tmp_path)
    server = make_server(deck, 0)
    assert server.RequestHandlerClass.timeout == 10
    assert server.daemon_threads
    server.server_close()


def test_two_servers_do_not_share_their_deck(tmp_path):
    (tmp_path / "1").mkdir()
    (tmp_path / "2").mkdir()
    servers = []
    for name in ("1", "2"):
        deck = make(tmp_path / name)
        (deck.panel / "name").write_text(name)
        servers.append(make_server(deck, 0))
        threading.Thread(target=servers[-1].serve_forever, daemon=True).start()
    bodies = [talk(server, b"GET /name HTTP/1.1\r\nHost: deck.test\r\n\r\n")[2] for server in servers]
    for server in servers:
        server.shutdown()
        server.server_close()
    assert bodies == [b"1", b"2"]
