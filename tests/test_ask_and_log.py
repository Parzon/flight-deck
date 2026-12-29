import json
import sys
from datetime import UTC, datetime, timedelta

import pytest

from flight_deck.config import ConfigError, parse_config
from flight_deck.log_book import LogBook
from flight_deck.outside import CommandResult, make_ask
from flight_deck.projects import describe_projects
from flight_deck.reading import SourceError

NOW = datetime(2026, 12, 29, 4, 0, tzinfo=UTC)


def agent(code, **more):
    return make_ask([sys.executable, "-c", code], **more)


def test_the_events_and_the_reply():
    seen = []
    code = "import sys; p = sys.stdin.read(); print('noise'); print('[1]'); print('{\"activity\": \"Reading\"}'); print('{\"reply\": \"%s\"}' % p.upper())"
    assert agent(code)("hi", seen.append) == "HI" and seen == [{"activity": "Reading"}]


@pytest.mark.parametrize(
    "code, why",
    [
        ("import sys; sys.exit('first\\nthe model is off')", "the model is off"),
        ('print(\'{"text": "a"}\')', "no reply"),
    ],
)
def test_no_reply_says_why(code, why):
    with pytest.raises(SourceError, match=why):
        agent(code)("x" * 300_000, lambda event: None)


def test_a_slow_agent_is_stopped_and_an_absent_one_reported():
    with pytest.raises(SourceError, match=r"within 0\.3 s"):
        agent("import time; time.sleep(30)", timeout_seconds=0.3)("x", lambda event: None)
    with pytest.raises(SourceError, match="cannot be started"):
        make_ask(["/no/such/program"])("x", lambda event: None)


RUN = {
    "id": "a",
    "kind": "task",
    "name": "q",
    "title": "t",
    "state": "ok",
    "started_at": "s",
    "ended_at": None,
    "summary": "",
}


def test_the_recorder_is_asked_rarely():
    calls = []

    def run(arguments, timeout):
        calls.append(arguments)
        return CommandResult(0, json.dumps({"runs": [RUN], "notes": []}))

    book = LogBook(["rec"], run)
    assert book.read(NOW)[0].title == "t"
    book.read(NOW + timedelta(seconds=14)), book.read(NOW + timedelta(seconds=15))
    assert len(calls) == 2 and calls[0][:3] == ["rec", "last", "--json"]


@pytest.mark.parametrize(
    "result",
    [
        CommandResult(1, "", "damaged"),
        CommandResult(0, "{}"),
        CommandResult(0, "x"),
        CommandResult(0, json.dumps({"runs": [{**RUN, "state": "odd"}]})),
    ],
)
def test_a_recorder_that_fails(result):
    with pytest.raises(SourceError):
        LogBook(["rec"], lambda arguments, timeout: result).read(NOW)


def test_the_agents_in_the_switchboard(tmp_path):
    config = parse_config(
        '[agents]\norchestrator = ["~/bin/ask", "-x"]\nrecorder = ["/bin/rec"]\n[paths]\ntalks = "~/t"',
        home=tmp_path,
        folder=tmp_path,
    )
    assert (
        config.orchestrator == (f"{tmp_path}/bin/ask", "-x")
        and config.recorder == ("/bin/rec",)
        and config.paths.talks == tmp_path / "t"
    )
    assert parse_config("", home=tmp_path, folder=tmp_path).orchestrator == ()
    with pytest.raises(ConfigError) as error:
        parse_config(
            '[agents]\norchestrator = "x"\nrecorder = []\nother = ["x"]', home=tmp_path, folder=tmp_path
        )
    assert sorted(p.split(":")[0] for p in error.value.problems) == [
        "agents.orchestrator",
        "agents.other",
        "agents.recorder",
    ]


def test_the_projects_for_a_model(tmp_path):
    file = tmp_path / "p.json"
    file.write_text(
        json.dumps(
            [
                {
                    "id": 7,
                    "title": "Lamp",
                    "status": "started",
                    "verdict": "build",
                    "pitch": "It listens.",
                    "file": "a/07.md",
                },
                {"id": 8, "title": "Bare", "status": "later"},
                5,
            ]
        )
    )
    assert (
        describe_projects(file)
        == "7 Lamp | build | started | It listens. | a/07.md\n8 Bare | no verdict | later"
    )
