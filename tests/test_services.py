import json
from datetime import UTC, datetime

import pytest

from flight_deck.config import Switch
from flight_deck.outside import CommandResult
from flight_deck.reading import SourceError
from flight_deck.services import (
    SHOW_COMMAND,
    TIMERS_COMMAND,
    NotConfirmed,
    SwitchRefused,
    UnknownService,
    parse_show,
    read_services,
    switch_service,
)

MODEL = Switch("model", "llm.service", "Language model", "Answers the agents.", "Model")
BACKUP = Switch("backup", "backup.timer", "Backup", "Copies everything.", "Foundation", guarded=True)
MODEL_ON = """Result=success
Id=llm.service
LoadState=loaded
ActiveState=active
SubState=running
StateChangeTimestamp=@1798481882
"""
BACKUP_OFF = """Id=backup.timer
LoadState=loaded
ActiveState=inactive
SubState=dead
StateChangeTimestamp=
Result=success
"""
WORKED = CommandResult(0, "")


class Systemd:
    """Plays systemctl: answers `show` from texts by unit, and remembers every command."""

    def __init__(self, units=None, timers=(), switching=WORKED):
        self.units = units or {"llm.service": MODEL_ON, "backup.timer": BACKUP_OFF}
        self.timers = timers
        self.switching = switching
        self.commands = []

    def __call__(self, arguments, timeout_seconds):
        arguments = tuple(arguments)
        self.commands.append(arguments)
        if arguments[: len(SHOW_COMMAND)] == tuple(SHOW_COMMAND):
            return CommandResult(0, "\n".join(self.units[unit] for unit in arguments[len(SHOW_COMMAND) :]))
        if arguments[: len(TIMERS_COMMAND)] == tuple(TIMERS_COMMAND):
            return CommandResult(0, json.dumps(self.timers))
        return self.switching


def test_show_is_split_into_units():
    first, second = parse_show(MODEL_ON + "\n" + BACKUP_OFF)
    assert (first["Id"], first["ActiveState"]) == ("llm.service", "active")
    assert (second["Id"], second["StateChangeTimestamp"]) == ("backup.timer", "")


def test_the_state_of_every_switch_in_order():
    timers = [{"next": 1798493400000000, "last": 0, "unit": "backup.timer", "activates": "backup.service"}]
    model, backup = read_services([MODEL, BACKUP], Systemd(timers=timers))
    assert (model.id, model.state, model.next_run_at, model.note) == ("model", "on", None, None)
    assert model.since == datetime(2026, 12, 28, 18, 18, 2, tzinfo=UTC)
    assert (backup.id, backup.state, backup.guarded, backup.since) == ("backup", "off", True, None)
    assert backup.next_run_at == datetime(2026, 12, 28, 21, 30, tzinfo=UTC)


def test_a_unit_that_is_not_installed_or_keeps_crashing():
    absent = "Id=llm.service\nLoadState=not-found\nActiveState=inactive\nSubState=dead\n"
    crashing = (
        "Id=llm.service\nLoadState=loaded\nActiveState=activating\nSubState=auto-restart\nResult=exit-code\n"
    )
    [service] = read_services([MODEL], Systemd({"llm.service": absent}))
    assert (service.state, service.note) == ("off", "not installed")
    [service] = read_services([MODEL], Systemd({"llm.service": crashing}))
    assert (service.state, service.note) == ("failed", "keeps restarting")


def test_without_switches_nothing_is_run():
    systemd = Systemd()
    assert read_services([], systemd) == ()
    assert systemd.commands == []


def test_switching_on_runs_one_command_and_returns_the_new_state():
    systemd = Systemd()
    service = switch_service([BACKUP, MODEL], "model", on=True, confirmed=False, run=systemd)
    assert systemd.commands[0] == ("systemctl", "--user", "enable", "--now", "--", "llm.service")
    assert (service.id, service.state) == ("model", "on")


def test_a_guarded_service_is_switched_off_only_when_confirmed():
    systemd = Systemd()
    with pytest.raises(NotConfirmed):
        switch_service([BACKUP], "backup", on=False, confirmed=False, run=systemd)
    assert systemd.commands == []
    assert switch_service([BACKUP], "backup", on=False, confirmed=True, run=systemd).state == "off"
    assert systemd.commands[0] == ("systemctl", "--user", "disable", "--now", "--", "backup.timer")


@pytest.mark.parametrize("service_id", ["llm.service", "ssh", "", "model; reboot"])
def test_only_ids_from_the_switchboard(service_id):
    systemd = Systemd()
    with pytest.raises(UnknownService):
        switch_service([MODEL], service_id, on=False, confirmed=True, run=systemd)
    assert systemd.commands == []


def test_the_message_of_systemd_is_passed_on():
    refusal = CommandResult(1, "", "Failed to enable unit: Unit file llm.service does not exist.\n")
    with pytest.raises(
        SwitchRefused, match=r"^Failed to enable unit: Unit file llm\.service does not exist\.$"
    ):
        switch_service([MODEL], "model", on=True, confirmed=False, run=Systemd(switching=refusal))


def test_a_failing_show_is_an_error():
    def run(arguments, timeout_seconds):
        return CommandResult(1, "", "Failed to connect to bus: No medium found\n")

    with pytest.raises(SourceError, match="Failed to connect to bus"):
        read_services([MODEL], run)
