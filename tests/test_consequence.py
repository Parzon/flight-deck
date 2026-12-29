"""Switches that could lock the owner out: they say what will happen, and ask once more."""

import json
from pathlib import Path

import pytest

from flight_deck.config import ConfigError, parse_config
from flight_deck.services import NotConfirmed
from flight_deck.web import Deck, answer

LOST = "Nobody can come in from outside any more."
HEADERS = {
    "host": "a.example",
    "origin": "https://a.example",
    "x-flight-deck": "1",
    "content-type": "application/json",
}


class Units:
    def __init__(self):
        self.switched = []

    def switch(self, service_id, on, confirmed):
        if not on and not confirmed:
            raise NotConfirmed("confirm it")
        self.switched.append((service_id, on))
        return {"id": service_id, "state": "on" if on else "off"}


def post(units, service_id, **body):
    raw = json.dumps(body).encode()
    deck = Deck(
        dict, None, units.switch, None, Path("."), frozenset({"a.example"}), consequences={"door": LOST}
    )
    got = answer(
        deck,
        "POST",
        f"/api/services/{service_id}",
        {**HEADERS, "content-length": str(len(raw))},
        lambda size: raw,
    )
    return got.status, json.loads(got.body)


def test_it_says_what_will_happen_and_needs_one_more_yes():
    units = Units()
    assert post(units, "door", on=False)[0] == 409
    assert post(units, "door", on=False, confirmed=True) == (409, {"error": LOST, "needs": "understood"})
    assert post(units, "door", on=False, confirmed=True, understood=False)[0] == 409
    assert post(units, "door", on=False, understood=True)[0] == 409, "the second yes cannot be left out"
    assert units.switched == []
    assert post(units, "door", on=False, confirmed=True, understood=True)[0] == 200
    assert units.switched == [("door", False)]


def test_on_and_other_services_are_as_before():
    units = Units()
    assert post(units, "door", on=True)[0] == 200
    assert post(units, "other", on=False, confirmed=True)[0] == 200
    assert post(units, "other", on=True, understood="yes")[0] == 400
    assert units.switched == [("door", True), ("other", False)]


SWITCH = '[[switch]]\nid = "door"\nunit = "door.service"\ntitle = "Door"\npurpose = "p"\ngroup = "g"\n'


def test_a_consequence_makes_a_switch_guarded():
    [switch] = parse_config(f'{SWITCH}consequence = "{LOST}"', home=Path("/h"), folder=Path("/f")).switches
    assert switch.guarded and switch.consequence == LOST
    [switch] = parse_config(SWITCH, home=Path("/h"), folder=Path("/f")).switches
    assert not switch.guarded and switch.consequence == ""
    for wrong in ('""', "true", "1"):
        with pytest.raises(ConfigError):
            parse_config(f"{SWITCH}consequence = {wrong}", home=Path("/h"), folder=Path("/f"))
