"""Decide whether a request may be answered at all, before anything looks at what it asks for.

The panel can stop programs, and any web page open in the owner's browser can send requests to 127.0.0.1. Three
things keep them out: the exact Host (a foreign name that resolves to 127.0.0.1 is refused), the Origin that
browsers add to every POST, and a header that a foreign page cannot send without permission.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

DECK_HEADER = "x-flight-deck"
MOST_BODY_BYTES = 64 * 1024
"""4,000 characters can take 48,000 bytes when each is written as two \\u escapes."""

METHODS = ("GET", "HEAD", "POST")


@dataclass(frozen=True)
class Refusal:
    """Why a request is not answered: the HTTP status, and a sentence for the JSON body."""

    status: int
    error: str


def allowed_hosts(port: int, extra_hosts: Iterable[str]) -> frozenset[str]:
    """The Host values the panel answers to: "127.0.0.1:PORT", "localhost:PORT", and `extra_hosts` exactly as they are.

    An extra host without a port means without a port: a proxy such as `tailscale serve` uses the standard one, which
    browsers leave out.
    """
    raise NotImplementedError


def check_request(method: str, headers: Mapping[str, str], hosts: frozenset[str]) -> Refusal | None:
    """None when the request may be answered, else the first of these that applies:

      1. 403  Host is absent, or not one of `hosts`. Compared as a whole, without regard to capitals: neither a
              longer name that contains an allowed one nor another port will do
      2. 405  the method is not one of METHODS. Methods are written in capitals
    and for POST only:
      3. 403  Origin is absent, or not "http://HOST" or "https://HOST" where HOST is this request's own Host.
              Compared as a whole, without regard to capitals. "null" is an Origin like any other wrong one
      4. 403  DECK_HEADER is not exactly "1"
      5. 415  Content-Type is not "application/json". Capitals and anything from the first ";" on are ignored, and
              so is white space around it
      6. 411  Transfer-Encoding is present, or Content-Length is absent or not made of the digits 0 to 9 only
      7. 413  Content-Length is more than MOST_BODY_BYTES

    `headers` has lower-case names. A header that was sent more than once arrives as its values joined by ", ", so a
    second Host or Origin never slips through. The error says which rule was broken, in your own words, without
    repeating what the request sent.
    """
    raise NotImplementedError
