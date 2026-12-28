from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from flight_deck.config import ConfigError, Switch, load_config, parse_config

HOME = Path("/home/owner")
FOLDER = Path("/srv/deck")
MODEL = """
[[switch]]
id = "model"
unit = "llm.service"
title = "Language model"
purpose = "Answers the agents."
group = "Model"
"""


def parse(text):
    return parse_config(text, home=HOME, folder=FOLDER)


def problems(text):
    with pytest.raises(ConfigError) as caught:
        parse(text)
    return caught.value.problems


def places(text):
    return sorted(problem.split(": ")[0] for problem in problems(text))


def test_an_empty_file_gives_the_defaults_and_no_switches():
    config = parse("")
    assert (config.port, config.time_zone, config.extra_hosts) == (9940, ZoneInfo("UTC"), ())
    assert config.model_url == "http://127.0.0.1:9931"
    assert config.switches == ()
    assert config.paths.panel == Path("/srv/deck/web")
    assert config.paths.queues == Path("/home/owner/local-ai/queues")
    assert config.paths.disk == Path("/")


def test_settings_replace_the_defaults():
    config = parse(
        """
        [deck]
        port = 8088
        time_zone = "Asia/Kolkata"
        extra_hosts = ["Deck.Example.ts.net"]
        model_url = "http://127.0.0.1:8001/"
        [paths]
        ideas = "~/ideas"
        panel = "/usr/share/deck"
        """
    )
    assert config.port == 8088
    assert config.time_zone == ZoneInfo("Asia/Kolkata")
    assert config.extra_hosts == ("deck.example.ts.net",)
    assert config.model_url == "http://127.0.0.1:8001"
    assert config.paths.ideas == Path("/home/owner/ideas")
    assert config.paths.panel == Path("/usr/share/deck")


def test_switches_keep_the_order_of_the_file():
    timer = '[[switch]]\nid = "backup"\nunit = "backup.timer"\ntitle = "B"\npurpose = "P"\ngroup = "G"\nguarded = true\n'
    assert parse(MODEL + timer).switches == (
        Switch("model", "llm.service", "Language model", "Answers the agents.", "Model", guarded=False),
        Switch("backup", "backup.timer", "B", "P", "G", guarded=True),
    )


def test_all_problems_are_reported_together():
    text = '[deck]\nport = 80\ncolour = "red"\n[paths]\nideas = ""\n' + MODEL.replace(
        "llm.service", "llm.mount"
    )
    assert places(text) == ["deck.colour", "deck.port", "paths.ideas", "switch[0].unit"]


def test_missing_and_unknown_keys_of_a_switch():
    found = problems('[[switch]]\nid = "a"\nunit = "a.service"\ntitle = "A"\ngroup = "G"\nicon = "x"\n')
    assert sorted(found) == ["switch[0].icon: unknown key", "switch[0].purpose: missing"]


def test_a_repeated_id_is_reported_for_the_later_switch():
    again = MODEL.replace("llm.service", "other.service")
    assert problems(MODEL + again) == ["switch[1].id: already used by an earlier switch"]


@pytest.mark.parametrize("unit", ["-H.service", "llm", "a b.service", "../x.service", "llm.service\\n"])
def test_a_unit_name_that_could_be_something_else_is_refused(unit):
    assert places(MODEL.replace("llm.service", unit)) == ["switch[0].unit"]


def test_text_that_is_not_toml():
    [problem] = problems("[deck\nport = 1")
    assert problem.startswith("switchboard: not valid TOML: ")


def test_loading_a_file_uses_its_own_folder(tmp_path):
    path = tmp_path / "switchboard.toml"
    path.write_text(MODEL, encoding="utf-8")
    config = load_config(path, home=HOME)
    assert config.paths.panel == tmp_path / "web"
    assert [switch.id for switch in config.switches] == ["model"]


def test_a_file_that_is_not_there(tmp_path):
    with pytest.raises(ConfigError) as caught:
        load_config(tmp_path / "none.toml", home=HOME)
    [problem] = caught.value.problems
    assert problem.startswith(str(tmp_path / "none.toml"))


def test_the_example_file_is_valid():
    example = Path(__file__).parent.parent / "switchboard.example.toml"
    config = load_config(example, home=HOME)
    assert [(switch.unit, switch.guarded) for switch in config.switches] == [
        ("llm.service", False),
        ("flight-deck.service", True),
        ("nightshift-tick.timer", False),
        ("ai-watchdog.timer", True),
        ("backup-work.timer", True),
    ]
