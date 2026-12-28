import pytest

from flight_deck.guard import allowed_hosts, check_request

HOSTS = allowed_hosts(8000, ["box.lan:8443", "box.lan"])
GOOD = {
    "host": "box.lan:8443",
    "origin": "https://box.lan:8443",
    "x-flight-deck": "1",
    "content-type": "application/json",
    "content-length": "2",
}


def status(changes, method="POST", without=()):
    headers = {name: value for name, value in {**GOOD, **changes}.items() if name not in without}
    refusal = check_request(method, headers, HOSTS)
    return refusal.status if refusal else None


def test_hosts():
    assert allowed_hosts(1234, []) == {"127.0.0.1:1234", "localhost:1234"}
    assert isinstance(HOSTS, frozenset)


@pytest.mark.parametrize(
    "host",
    [
        "box.lan:8000",
        "box.lan:",
        "xbox.lan",
        "box.lan.evil.example",
        "box.lan, box.lan",
        " box.lan",
        "127.0.0.1",
        "[::1]:8000",
        "0.0.0.0:8000",
        "2130706433:8000",
    ],
)
def test_a_host_is_compared_as_a_whole(host):
    assert status({"host": host, "origin": f"http://{host}"}) == 403
    assert status({"host": host}, method="GET") == 403


def test_no_host_at_all():
    assert status({}, without=["host"]) == 403
    assert status({"origin": "http://"}, without=["host"]) == 403


def test_capitals_do_not_matter_in_host_origin_and_type():
    assert (
        status({"host": "BOX.lan:8443", "origin": "HTTPS://box.LAN:8443", "content-type": "Application/JSON"})
        is None
    )


@pytest.mark.parametrize(
    "origin",
    [
        "https://box.lan",
        "https://box.lan:8443/",
        "https://box.lan:8443.evil.example",
        "ftp://box.lan:8443",
        "",
        "https://box.lan:8443, https://box.lan:8443",
        "https://evil.example?https://box.lan:8443",
        "http://localhost:8000",
    ],
)
def test_an_origin_is_compared_as_a_whole_with_the_host_of_the_request(origin):
    assert status({"origin": origin}) == 403


@pytest.mark.parametrize("value", ["", "0", "true", "11", " 1", "1, 1"])
def test_the_deck_header_is_exactly_1(value):
    assert status({"x-flight-deck": value}) == 403


@pytest.mark.parametrize(
    ("content_type", "expected"),
    [
        ("application/json; charset=utf-8", None),
        (" application/json ;x=y", None),
        ("text/plain", 415),
        ("application/jsonp", 415),
        ("application/x-www-form-urlencoded", 415),
        ("text/plain; application/json", 415),
        ("", 415),
    ],
)
def test_content_types(content_type, expected):
    assert status({"content-type": content_type}) == expected


@pytest.mark.parametrize(
    ("length", "expected"),
    [
        ("0", None),
        ("65536", None),
        ("65537", 413),
        ("9" * 5000, 413),
        ("-1", 411),
        ("+5", 411),
        ("1.5", 411),
        ("5, 5", 411),
        ("", 411),
        ("٣", 411),
        ("0x10", 411),
        ("1_0", 411),
        ("5\n", 411),
    ],
)
def test_lengths(length, expected):
    assert status({"content-length": length}) == expected


def test_a_body_in_chunks_is_refused_even_with_a_length():
    assert status({"transfer-encoding": "chunked"}) == 411
    assert status({"transfer-encoding": "identity"}, without=["content-length"]) == 411


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "get", ""])
def test_methods_that_are_not_answered(method):
    assert status({}, method=method) == 405


def test_the_first_rule_that_is_broken_decides():
    bad = {"origin": "null", "x-flight-deck": "2", "content-type": "text/plain", "content-length": "x"}
    assert status({**bad, "host": "evil"}, method="PUT") == 403
    assert status(bad) == 403
    assert status({"content-type": "text/plain", "content-length": "99999999"}) == 415
    assert status({"transfer-encoding": "chunked", "content-length": "99999999"}) == 411


def test_reading_ignores_all_other_headers():
    assert (
        status(
            {"origin": "http://evil.example", "content-length": "5", "content-type": "x"},
            method="GET",
            without=["x-flight-deck"],
        )
        is None
    )


def test_the_reason_never_repeats_the_request():
    for changes in (
        {"host": "secret-host"},
        {"origin": "secret-origin"},
        {"x-flight-deck": "secret"},
        {"content-type": "secret/type"},
        {"content-length": "secret"},
    ):
        refusal = check_request("POST", {**GOOD, **changes}, HOSTS)
        assert refusal.error.strip()
        assert "secret" not in refusal.error
