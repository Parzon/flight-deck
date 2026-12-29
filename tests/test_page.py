"""The page works at any address: alone at the root, and behind the login at /panel/."""

import re
from pathlib import Path

WEB = Path(__file__).parents[1] / "web"


def test_the_page_asks_only_for_relative_addresses():
    """The one absolute address belongs to the login in front of the panel, and is asked for only when it says so."""
    for file in (*WEB.glob("*.js"), *WEB.glob("*.html"), *WEB.glob("*.css")):
        found = re.findall(r"""["'`(](/(?!/)[a-z][\w/.-]*)""", file.read_text("utf-8"))
        assert set(found) <= {"/front-door/confirm.js", "/panel"}, file.name


def test_leaving_it_on_is_the_first_answer():
    page = (WEB / "index.html").read_text("utf-8")
    assert page.index("Leave it on") < page.index("Switch off")
