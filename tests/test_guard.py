import pytest

from flight_deck.guard import MOST_BODY_BYTES, allowed_hosts, check_request

HOSTS = allowed_hosts(9940, ["deck.example.ts.net"])
POST = {
    "host": "localhost:9940",
    "origin": "http://localhost:9940",
    "x-flight-deck": "1",
    "content-type": "application/json",
    "content-length": "12",
}


def status(method, headers):
    refusal = check_request(method, headers, HOSTS)
    return refusal.status if refusal else None


def without(name):
    return {key: value for key, value in POST.items() if key != name}


def test_the_hosts_that_are_allowed():
    assert allowed_hosts(9940, ["deck.example.ts.net"]) == {
        "127.0.0.1:9940",
        "localhost:9940",
        "deck.example.ts.net",
    }


@pytest.mark.parametrize("host", ["127.0.0.1:9940", "localhost:9940", "Deck.Example.ts.net"])
def test_reading_needs_only_an_allowed_host(host):
    assert status("GET", {"host": host}) is None
    assert status("HEAD", {"host": host}) is None


@pytest.mark.parametrize(
    "host", ["", "evil.example", "localhost", "localhost:9941", "localhost:9940.evil.example"]
)
def test_other_hosts_are_refused(host):
    assert status("GET", {"host": host}) == 403
    assert status("POST", {**POST, "host": host, "origin": f"http://{host}"}) == 403


def test_a_complete_post_is_allowed():
    assert status("POST", POST) is None
    tunnel = {"host": "deck.example.ts.net", "origin": "https://deck.example.ts.net"}
    assert status("POST", {**POST, **tunnel}) is None


@pytest.mark.parametrize("origin", ["null", "http://evil.example", "http://127.0.0.1:9940", "localhost:9940"])
def test_a_post_from_another_page_is_refused(origin):
    assert status("POST", {**POST, "origin": origin}) == 403


def test_each_header_of_a_post_is_needed():
    assert status("POST", without("origin")) == 403
    assert status("POST", without("x-flight-deck")) == 403
    assert status("POST", without("content-type")) == 415
    assert status("POST", without("content-length")) == 411


def test_the_size_of_the_body_is_limited():
    assert status("POST", {**POST, "content-length": str(MOST_BODY_BYTES)}) is None
    assert status("POST", {**POST, "content-length": str(MOST_BODY_BYTES + 1)}) == 413


def test_other_methods():
    assert status("DELETE", POST) == 405
    assert status("DELETE", {**POST, "host": "evil.example"}) == 403


def test_the_reason_does_not_repeat_the_request():
    refusal = check_request("GET", {"host": "<script>evil.example"}, HOSTS)
    assert refusal.error
    assert "evil" not in refusal.error
