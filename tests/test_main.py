import http.client
import json
import socket
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from flight_deck.__main__ import EXIT_CANNOT_START, EXIT_OK, EXIT_USAGE, assemble, main, serve
from flight_deck.config import load_config
from flight_deck.history import History
from flight_deck.model_server import DayTotals
from flight_deck.outside import CommandResult
from flight_deck.reading import SourceError

SECTIONS = ["host", "gpu", "model", "claude", "queues", "services", "news", "projects", "ideas", "alerts"]
SERVICE = """Result=success
Id=llm.service
LoadState=loaded
ActiveState=active
SubState=running
StateChangeTimestamp=@1798481882
"""


def run(arguments, timeout_seconds):
    if arguments[0] == "systemctl":
        return CommandResult(0, SERVICE if "show" in arguments else "")
    if "--query-gpu" in arguments[1]:
        return CommandResult(0, "Test Card, 40376, 49140, 100, 70, 298.54, 300.00")
    return CommandResult(0, "137674, /usr/bin/llama-server, 27904")


def fetch(url, timeout_seconds):
    pages = {
        "/v1/models": '{"data": [{"id": "glimmer"}]}',
        "/metrics": "llamacpp:tokens_predicted_total 900\nllamacpp:prompt_tokens_total 50",
        "/slots": '[{"id": 0, "is_processing": false}]',
    }
    return pages[url.removeprefix("http://127.0.0.1:9931")]


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def switchboard(tmp_path):
    """A switchboard whose paths all lie in a temporary folder."""
    for folder in ("web", "queues", "transcripts"):
        (tmp_path / folder).mkdir()
    (tmp_path / "web" / "index.html").write_text("<!doctype html><title>Deck</title>")
    (tmp_path / "projects.json").write_text('[{"id": 1, "title": "Night Shift", "status": "running"}]')
    path = tmp_path / "switchboard.toml"
    path.write_text(
        f"""
        [deck]
        port = {free_port()}
        [paths]
        history = "history.sqlite3"
        ideas = "ideas"
        projects = "projects.json"
        briefings = "briefings"
        queues = "queues"
        transcripts = "transcripts"
        gpu_mode = "gpu-mode"
        active_model = "active-model"
        model_profiles = "profiles"
        disk = "."
        [[switch]]
        id = "model"
        unit = "llm.service"
        title = "Language model"
        purpose = "Answers the agents."
        group = "Model"
        """
    )
    return path


def test_checking_a_good_switchboard(switchboard, capsys):
    assert main(["check-config", "--config", str(switchboard)]) == EXIT_OK
    assert capsys.readouterr().out == f"{switchboard}: ok, 1 switches\n"


def test_checking_a_bad_switchboard(tmp_path, capsys):
    path = tmp_path / "bad.toml"
    path.write_text('[deck]\nport = 1\ncolour = "red"\n')
    assert main(["check-config", "--config", str(path)]) == EXIT_USAGE
    output = capsys.readouterr()
    assert output.out == ""
    assert sorted(line.split(": ")[0] for line in output.err.splitlines()) == ["deck.colour", "deck.port"]


def test_the_state_on_the_command_line(switchboard, capsys):
    assert main(["state", "--config", str(switchboard)], run=run, fetch=fetch) == EXIT_OK
    state = json.loads(capsys.readouterr().out)
    assert list(state) == ["now", "version", *SECTIONS]
    assert [name for name in SECTIONS if not state[name]["ok"]] == ["news"]
    assert state["gpu"]["value"]["holders"] == [{"name": "llama-server", "memory_mib": 27904}]
    assert state["model"]["value"]["id"] == "glimmer"
    assert state["services"]["value"][0]["state"] == "on"
    assert state["projects"]["value"][0]["title"] == "Night Shift"


def test_one_dead_source_does_not_hide_the_others(switchboard):
    def dead(url, timeout_seconds):
        raise SourceError("connection refused")

    config = load_config(switchboard, home=Path("/nowhere"))
    parts = assemble(config, saved=None, run=run, fetch=dead)
    state = parts.states.read()
    assert (state.readings["model"].ok, state.readings["gpu"].ok) == (False, True)
    assert "model-down" in [alert.code for alert in state.readings["alerts"].value]
    assert parts.totals() is None


def wait_for(condition):
    for _ in range(100):
        if condition():
            return True
        time.sleep(0.05)
    return False


def test_serving_until_it_is_stopped(switchboard):
    config, stop, codes = load_config(switchboard, home=Path("/nowhere")), threading.Event(), []
    history = History(config.paths.history)
    today = datetime.now(UTC).date()
    history.save_totals(DayTotals(today, 100, 10, 800, 40))
    thread = threading.Thread(target=lambda: codes.append(serve(config, stop, run=run, fetch=fetch)))
    thread.start()

    def request(method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", config.port, timeout=10)
        headers = {
            "Origin": f"http://127.0.0.1:{config.port}",
            "X-Flight-Deck": "1",
            "Content-Type": "application/json",
        }
        connection.request(method, path, body, headers)
        reply = connection.getresponse()
        content = reply.read()
        connection.close()
        return reply.status, content

    def answers():
        try:
            return request("GET", "/")[0] == 200
        except ConnectionError:
            return False

    try:
        assert wait_for(answers)
        assert json.loads(request("GET", "/api/state")[1])["model"]["value"]["output_tokens_today"] == 200
        assert request("POST", "/api/ideas", '{"text": "a lamp"}')[0] == 201
        assert len(list(config.paths.ideas.glob("*.md"))) == 1
        assert request("POST", "/api/services/model", '{"on": true}')[0] == 200
        assert wait_for(lambda: history.load_totals().output_tokens == 200)
    finally:
        stop.set()
        thread.join(10)
        history.close()
    assert codes == [EXIT_OK]


def test_a_port_that_is_taken(switchboard, capsys):
    config = load_config(switchboard, home=Path("/nowhere"))
    with socket.socket() as other:
        other.bind(("127.0.0.1", config.port))
        other.listen()
        assert serve(config, threading.Event(), run=run, fetch=fetch) == EXIT_CANNOT_START
    assert str(config.port) in capsys.readouterr().err
