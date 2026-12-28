from pathlib import Path

import pytest

from flight_deck.config import ConfigError, load_config, parse_config

HOME = Path("/home/someone")
FOLDER = Path("/etc/deck")


def switch(**changes):
    fields = {
        "id": "news",
        "unit": "news.timer",
        "title": "News",
        "purpose": "Reads.",
        "group": "Jobs",
        **changes,
    }
    lines = [
        f"{key} = {str(value).lower() if isinstance(value, bool) else repr(value)}"
        for key, value in fields.items()
    ]
    return "[[switch]]\n" + "\n".join(lines) + "\n"


def parse(text):
    return parse_config(text, home=HOME, folder=FOLDER)


def places(text):
    with pytest.raises(ConfigError) as caught:
        parse(text)
    assert str(caught.value) == "\n".join(caught.value.problems)
    return sorted(problem.split(": ")[0] for problem in caught.value.problems)


@pytest.mark.parametrize("port", ["1023", "65536", "true", "9940.0", '"9940"', "-1"])
def test_ports_that_are_refused(port):
    assert places(f"[deck]\nport = {port}") == ["deck.port"]


@pytest.mark.parametrize("port", [1024, 65535])
def test_ports_at_the_limits(port):
    assert parse(f"[deck]\nport = {port}").port == port


@pytest.mark.parametrize("zone", ['"Asia"', '"Mars/Base"', '"../UTC"', '""', '"/etc/localtime"', "5"])
def test_time_zones_that_do_not_exist(zone):
    assert places(f"[deck]\ntime_zone = {zone}") == ["deck.time_zone"]


@pytest.mark.parametrize(
    "hosts",
    ['"a.example"', "[1]", '["http://a.example"]', '["a b"]', '["a.example/x"]', '[""]', '["a.example\\n"]'],
)
def test_extra_hosts_that_are_refused(hosts):
    assert places(f"[deck]\nextra_hosts = {hosts}") in (
        ["deck.extra_hosts"],
        ["deck.extra_hosts[0]"],
    )  # the place may name the entry


def test_extra_hosts_with_and_without_port():
    assert parse('[deck]\nextra_hosts = ["BOX.example:8443", "box"]').extra_hosts == (
        "box.example:8443",
        "box",
    )


def test_model_url():
    assert parse('[deck]\nmodel_url = "http://box:1//"').model_url == "http://box:1"
    assert places('[deck]\nmodel_url = "file:///etc/passwd"') == ["deck.model_url"]
    assert places("[deck]\nmodel_url = 3") == ["deck.model_url"]


def test_paths_from_home_folder_and_root():
    paths = parse(
        '[paths]\nideas = "~"\nqueues = "q/list"\nhistory = "~/h.db"\ndisk = "/mnt"\nprojects = "~x/p"'
    ).paths
    assert (paths.ideas, paths.history, paths.disk) == (HOME, HOME / "h.db", Path("/mnt"))
    assert (paths.queues, paths.projects) == (FOLDER / "q/list", FOLDER / "~x/p")


def test_paths_that_are_refused():
    assert places('[paths]\nideas = 5\nqueues = ""\nmusic = "/m"') == [
        "paths.ideas",
        "paths.music",
        "paths.queues",
    ]


def test_unknown_top_level_keys_and_wrong_kinds_of_table():
    assert places('deck = 1\npaths = "x"\nswitches = []\n') == ["deck", "paths", "switches"]
    assert places("[switch]\nid = 'a'") == ["switch"]
    assert set(places("switch = [1, 2]")) == {"switch"}  # one problem, or one for each entry


def test_every_switch_is_checked_and_counted_from_zero():
    text = switch() + switch(id="B", unit="b.service") + switch(id="c", unit="c.service", guarded="yes")
    assert places(text) == ["switch[1].id", "switch[2].guarded"]


def test_a_repeated_unit():
    assert places(switch() + switch(id="other")) == ["switch[1].unit"]


def test_a_repeated_id_is_found_although_the_first_switch_has_another_mistake():
    assert places(switch(title=" ") + switch(unit="b.service")) == ["switch[0].title", "switch[1].id"]


@pytest.mark.parametrize("value", ["a" * 41, "-a", "a/b", "a\\n", "A", "é"])
def test_ids_that_are_refused(value):
    assert places(switch().replace("'news'", f'"{value}"')) == ["switch[0].id"]


@pytest.mark.parametrize(
    "unit", ["--now.service", "x.socket", "x.service ", "x;y.timer", "é.service", ".service"]
)
def test_units_that_are_refused(unit):
    assert places(switch(unit=unit)) == ["switch[0].unit"]


@pytest.mark.parametrize("unit", ["app@one.service", "a_b-c.d:e.timer", "a" * 200 + ".service"])
def test_units_that_are_accepted(unit):
    assert parse(switch(unit=unit)).switches[0].unit == unit


def test_missing_keys_of_an_empty_switch():
    assert places("[[switch]]\n") == [
        f"switch[0].{name}" for name in ("group", "id", "purpose", "title", "unit")
    ]


def test_text_of_other_types():
    assert places(switch(title=3, group="  ")) == ["switch[0].group", "switch[0].title"]


def test_a_file_that_is_not_utf8(tmp_path):
    path = tmp_path / "s.toml"
    path.write_bytes(b"[deck]\n# \xff\xfe\n")
    with pytest.raises(ConfigError) as caught:
        load_config(path, home=HOME)
    assert len(caught.value.problems) == 1
    assert caught.value.problems[0].startswith(str(path))


def test_a_relative_file_name_still_gives_absolute_paths(tmp_path, monkeypatch):
    (tmp_path / "s.toml").write_text(switch(title="समाचार"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    config = load_config(Path("s.toml"), home=HOME)
    assert config.paths.panel == tmp_path / "web"
    assert config.switches[0].title == "समाचार"
