import http.client
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import flight_deck.__main__ as program
from flight_deck.__main__ import EXIT_CANNOT_START, EXIT_OK, EXIT_USAGE, assemble, main, serve
from flight_deck.config import load_config
from flight_deck.history import History
from flight_deck.model_server import DayTotals
from flight_deck.reading import SourceError


def no_program(arguments, timeout_seconds):
    raise SourceError(f"{arguments[0]} cannot be started: No such file or directory")


def no_server(url, timeout_seconds):
    raise SourceError(f"{url} does not answer")


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def write(folder, zone="UTC", extra=""):
    names = (
        "history",
        "ideas",
        "projects",
        "briefings",
        "queues",
        "transcripts",
        "gpu_mode",
        "active_model",
        "model_profiles",
    )
    paths = "\n".join(f'{name} = "{name}"' for name in names)
    path = folder / "board.toml"
    path.write_text(
        f'[deck]\nport = {free_port()}\ntime_zone = "{zone}"\nextra_hosts = ["deck.test"]\n[paths]\ndisk = "."\n{paths}\n{extra}'
    )
    return path


def load(path):
    return load_config(path, home=Path("/nowhere"))


def test_no_command_and_a_wrong_command(capsys):
    assert main([]) == EXIT_OK
    assert "check-config" in capsys.readouterr().out
    with pytest.raises(SystemExit) as caught:
        main(["fly"])
    assert caught.value.code == 2


@pytest.mark.parametrize("command", ["serve", "state", "check-config"])
def test_every_command_needs_a_usable_switchboard(command, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main([command], run=no_program, fetch=no_server) == EXIT_USAGE
    output = capsys.readouterr()
    assert output.out == ""
    assert "switchboard.toml" in output.err
    assert list(tmp_path.iterdir()) == []


def test_check_config_touches_nothing(tmp_path, capsys):
    path = write(tmp_path)
    assert main(["check-config", "--config", str(path)], run=no_program, fetch=no_server) == EXIT_OK
    assert "ok, 0 switches" in capsys.readouterr().out
    assert [entry.name for entry in tmp_path.iterdir()] == ["board.toml"]


def test_home_is_the_users_home(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / "s.toml"
    path.write_text('[paths]\nideas = "~/my-ideas"\nhistory = "~/h"\n')
    (tmp_path / "my-ideas").mkdir()
    (tmp_path / "my-ideas" / "a.md").write_text(
        "---\nid: a\nstatus: open\ncreated: 2026-01-01T00:00:00Z\n---\n\nएक\n"
    )
    assert main(["state", "--config", str(path)], run=no_program, fetch=no_server) == EXIT_OK
    state = json.loads(capsys.readouterr().out)
    assert state["ideas"]["value"]["open"] == 1
    assert state["ideas"]["value"]["latest"][0]["text"] == "एक\n"


def test_a_machine_where_nothing_works_still_has_a_state(tmp_path, capsys):
    assert main(["state", "--config", str(write(tmp_path))], run=no_program, fetch=no_server) == EXIT_OK
    state = json.loads(capsys.readouterr().out)
    assert {name for name, section in state.items() if isinstance(section, dict) and section["ok"]} == {
        "host",
        "services",
        "ideas",
        "alerts",
    }


def test_the_state_command_does_not_change_the_saved_totals(tmp_path, capsys):
    config = load(write(tmp_path))
    totals = DayTotals(date(2020, 1, 1), 5, 6, 7, 8)
    history = History(config.paths.history)
    history.save_totals(totals)

    def fetch(url, timeout_seconds):
        path = url.rsplit(":9931", 1)[1]
        return {
            "/v1/models": '{"data": [{"id": "m"}]}',
            "/slots": "[]",
            "/metrics": "llamacpp:tokens_predicted_total 107\nllamacpp:prompt_tokens_total 9",
        }[path]

    assert main(["state", "--config", str(tmp_path / "board.toml")], run=no_program, fetch=fetch) == EXIT_OK
    assert json.loads(capsys.readouterr().out)["model"]["value"]["output_tokens_today"] == 100
    assert history.load_totals() == totals
    history.close()


@pytest.mark.parametrize("command", ["state", "serve"])
def test_a_history_from_a_newer_version(tmp_path, capsys, command):
    path = write(tmp_path)
    with sqlite3.connect(tmp_path / "history") as connection:
        connection.execute("PRAGMA user_version = 99")
    assert main([command, "--config", str(path)], run=no_program, fetch=no_server) == EXIT_CANNOT_START
    output = capsys.readouterr()
    assert (output.out, len(output.err.strip().splitlines())) == ("", 1)


def test_assembling_reads_and_writes_nothing(tmp_path):
    config = load(write(tmp_path))
    saved = DayTotals(date(2020, 1, 1), 1, 2, 3, 4)
    parts = assemble(config, saved=saved, run=no_program, fetch=no_server)
    assert parts.totals() == saved
    assert [entry.name for entry in tmp_path.iterdir()] == ["board.toml"]


def test_news_use_the_owners_day_and_the_model_the_mode_file(tmp_path):
    # UTC+14 and UTC-12: at any moment at least one of the two has another date than UTC
    for zone in ("Pacific/Kiritimati", "Etc/GMT+12"):
        folder = tmp_path / zone.replace("/", "-").replace("+", "")
        folder.mkdir()
        config = load(write(folder, zone))
        today = datetime.now(ZoneInfo(zone)).date()
        for day in (today + timedelta(days=1), today):
            (folder / "briefings" / day.isoformat()).mkdir(parents=True)
            (folder / "briefings" / day.isoformat() / "meta.json").write_text('{"items": []}')
        (folder / "gpu_mode").write_text("media\n")
        readings = assemble(config, saved=None, run=no_program, fetch=no_server).states.read().readings
        assert readings["news"].value.date == today
        assert "media" in readings["model"].why
        assert "model-down" not in [alert.code for alert in readings["alerts"].value]


def test_the_host_comes_from_the_given_proc(tmp_path):
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc" / "uptime").write_text("77.9 1")
    (tmp_path / "proc" / "loadavg").write_text("3.25 1 1 1/1 1")
    (tmp_path / "proc" / "meminfo").write_text("MemTotal: 4096 kB\nMemAvailable: 1024 kB\n")
    parts = assemble(
        load(write(tmp_path)), saved=None, run=no_program, fetch=no_server, proc=tmp_path / "proc"
    )
    host = parts.states.read().readings["host"].value
    assert (host.uptime_seconds, host.load_1m, host.memory_used_mib) == (77, 3.25, 3)
    assert host.cores >= 1


def test_a_taken_port_closes_the_history(tmp_path, capsys):
    config = load(write(tmp_path))
    with socket.socket() as other:
        other.bind(("127.0.0.1", config.port))
        other.listen()
        before = threading.active_count()
        assert serve(config, threading.Event(), run=no_program, fetch=no_server) == EXIT_CANNOT_START
        assert threading.active_count() <= before
    assert not (tmp_path / "history-wal").exists()  # SQLite removes it when the last connection is closed


def test_a_sampler_that_breaks_ends_the_service(tmp_path, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise TypeError("a mistake in the program")

    monkeypatch.setattr(program, "take_sample", broken)
    config, stop, codes = load(write(tmp_path)), threading.Event(), []
    thread = threading.Thread(
        target=lambda: codes.append(serve(config, stop, run=no_program, fetch=no_server)), daemon=True
    )
    thread.start()
    thread.join(8)
    assert codes == [EXIT_CANNOT_START]
    assert "a mistake in the program" in caplog.text


def ask(port, method, path, host, body=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {
        "Host": host,
        "Origin": f"https://{host}",
        "X-Flight-Deck": "1",
        "Content-Type": "application/json",
    }
    connection.request(method, path, body, headers)
    reply = connection.getresponse()
    status, content = reply.status, json.loads(reply.read())
    connection.close()
    return status, content


def test_the_whole_service_as_a_process(tmp_path):
    switches = "".join(
        f'[[switch]]\nid = "{name}"\nunit = "{name}.service"\ntitle = "T"\npurpose = "P"\ngroup = "G"\nguarded = {guarded}\n'
        for name, guarded in (("guarded", "true"), ("free", "false"))
    )
    path = write(tmp_path, extra=switches)
    port = load(path).port
    environment = {**os.environ, "PYTHONPATH": "src", "PATH": str(tmp_path / "no-programs")}
    process = subprocess.Popen(
        [sys.executable, "-m", "flight_deck", "serve", "--config", str(path)],
        env=environment,
        stderr=subprocess.PIPE,
        text=True,
    )
    watchdog = threading.Timer(60, process.kill)  # a silent service must not hang the test
    watchdog.start()
    try:
        assert any(f":{port}" in process.stderr.readline() for _ in range(5))  # 127.0.0.1 or localhost
        for _ in range(100):
            try:
                status, state = ask(port, "GET", "/api/state", "deck.test")
                break
            except ConnectionError:
                time.sleep(0.05)
        assert (status, state["gpu"]["ok"]) == (200, False)
        assert ask(port, "GET", "/api/state", f"localhost:{port}")[0] == 200
        assert ask(port, "GET", "/api/state", "evil.test")[0] == 403
        assert ask(port, "POST", "/api/services/guarded", "deck.test", '{"on": false}')[0] == 409
        assert ask(port, "POST", "/api/services/free", "deck.test", '{"on": false}')[0] == 502
        assert ask(port, "POST", "/api/services/free.service", "deck.test", '{"on": true}')[0] == 404
        first = ask(port, "POST", "/api/ideas", "deck.test", '{"text": "twice"}')
        assert first == ask(port, "POST", "/api/ideas", "deck.test", '{"text": "twice"}')
        status, history = ask(port, "GET", "/api/history?metric=host.load_1m&minutes=5", "deck.test")
        assert (status, len(history["points"])) == (200, 20)
        last = datetime.fromisoformat(history["points"][-1][0])
        assert abs(datetime.now(UTC) - last) < timedelta(seconds=30)
        assert ask(port, "GET", "/api/history?metric=nope", "deck.test")[0] == 400
        process.send_signal(signal.SIGTERM)
        assert process.wait(10) == 0
    finally:
        watchdog.cancel()
        process.kill()
        rest = process.stderr.read()
        process.stderr.close()
        process.wait()
    assert "Traceback" not in rest
