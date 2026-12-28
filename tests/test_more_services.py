import json
from datetime import UTC, datetime

import pytest

from flight_deck.config import Switch
from flight_deck.outside import CommandResult
from flight_deck.reading import SourceError
from flight_deck.services import (
    READ_TIMEOUT_SECONDS,
    SHOW_COMMAND,
    SWITCH_TIMEOUT_SECONDS,
    TIMERS_COMMAND,
    NotConfirmed,
    SwitchRefused,
    describe,
    parse_show,
    read_services,
    switch_service,
)


def make(unit, *, id="x", guarded=False):
    return Switch(id, unit, "Title", "Purpose", "Group", guarded)


def full(**properties):
    """All properties that systemd always sends, with the given ones changed."""
    usual = {
        "LoadState": "loaded",
        "ActiveState": "inactive",
        "SubState": "dead",
        "Result": "success",
        "StateChangeTimestamp": "",
    }
    return {"Id": "a.service", **usual, **properties}


def block(unit, **properties):
    return "".join(f"{name}={value}\n" for name, value in full(Id=unit, **properties).items())


class Recorder:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, arguments, timeout_seconds):
        self.calls.append((tuple(arguments), timeout_seconds))
        about_timers = tuple(arguments[: len(TIMERS_COMMAND)]) == tuple(TIMERS_COMMAND)
        answer = self.answers.pop(
            -1 if about_timers else 0
        )  # the timer list is given last, asked at any time
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, CommandResult) else CommandResult(0, answer)


@pytest.mark.parametrize(
    ("properties", "state", "note"),
    [
        ({"LoadState": "not-found", "ActiveState": "failed"}, "off", "not installed"),
        (
            {"LoadState": "loaded", "ActiveState": "failed", "SubState": "failed", "Result": "oom-kill"},
            "failed",
            "ended with: oom-kill",
        ),
        ({"LoadState": "loaded", "ActiveState": "activating", "SubState": "start-pre"}, "starting", None),
        (
            {"LoadState": "loaded", "ActiveState": "activating", "SubState": "auto-restart"},
            "failed",
            "keeps restarting",
        ),
        ({"LoadState": "loaded", "ActiveState": "active", "SubState": "waiting"}, "on", None),
        ({"LoadState": "loaded", "ActiveState": "reloading"}, "on", None),
        ({"LoadState": "loaded", "ActiveState": "deactivating", "SubState": "stop-sigterm"}, "on", None),
        ({"LoadState": "loaded", "ActiveState": "inactive", "Result": "exit-code"}, "off", None),
        ({"LoadState": "masked", "ActiveState": "inactive"}, "off", None),
    ],
)
def test_the_words_of_systemd(properties, state, note):
    service = describe(make("a.service", guarded=True), full(**properties), None)
    assert (service.state, service.note, service.guarded) == (state, note, True)
    assert (service.title, service.purpose, service.group) == ("Title", "Purpose", "Group")


def test_since_is_utc_and_can_be_unknown():
    since = describe(make("a.service"), full(StateChangeTimestamp="@1767225600"), None).since
    assert since == datetime(2026, 1, 1, tzinfo=UTC)
    assert describe(make("a.service"), full(StateChangeTimestamp=""), None).since is None


def test_values_can_contain_an_equals_sign_and_blocks_more_than_one_empty_line():
    assert parse_show("\nId=a\nEnv=B=C=D\n\n\n\nId=b\n\n") == [{"Id": "a", "Env": "B=C=D"}, {"Id": "b"}]
    assert parse_show("") == []


def test_one_command_for_all_units_and_one_for_the_timers_only():
    answers = "\n".join(block(name, ActiveState="active") for name in ("a.service", "b.timer", "c.timer"))
    timers = [{"next": None, "unit": "b.timer"}, {"next": 1767225600000000, "unit": "c.timer"}]
    run = Recorder(answers, json.dumps(timers))
    services = read_services([make("a.service"), make("b.timer"), make("c.timer")], run)
    assert sorted(run.calls) == [
        ((*TIMERS_COMMAND, "b.timer", "c.timer"), READ_TIMEOUT_SECONDS),
        ((*SHOW_COMMAND, "a.service", "b.timer", "c.timer"), READ_TIMEOUT_SECONDS),
    ]
    assert [service.next_run_at for service in services] == [None, None, datetime(2026, 1, 1, tzinfo=UTC)]


def test_no_timers_no_timer_command():
    run = Recorder(block("a.service", ActiveState="active"))
    read_services([make("a.service")], run)
    assert len(run.calls) == 1


def test_a_timer_that_systemd_does_not_list_and_one_with_zero():
    answers = block("a.timer", ActiveState="active") + "\n" + block("b.timer")
    run = Recorder(answers, '[{"next": 0, "unit": "b.timer"}]')
    assert [service.next_run_at for service in read_services([make("a.timer"), make("b.timer")], run)] == [
        None,
        None,
    ]


@pytest.mark.parametrize("timers", ["", "0 timers listed.", '{"next": 1}', "[3]", "null"])
def test_a_timer_list_that_cannot_be_read(timers):
    with pytest.raises(SourceError):
        read_services([make("a.timer")], Recorder(block("a.timer", ActiveState="active"), timers))


def test_a_different_number_of_answers_is_never_guessed_at():
    with pytest.raises(SourceError):
        read_services(
            [make("a.service"), make("b.service")], Recorder(block("b.service", ActiveState="active"))
        )


@pytest.mark.parametrize(
    "unit", ["--all.service", "a.socket", "a.service ", "a.service\n", "a b.timer", "$(id).service"]
)
def test_a_unit_name_that_is_not_one_never_reaches_systemctl(unit):
    run = Recorder()
    with pytest.raises(ValueError):
        read_services([make("fine.service"), make(unit)], run)
    with pytest.raises(ValueError):
        switch_service([make(unit)], "x", on=True, confirmed=True, run=run)
    assert run.calls == []


def test_a_guarded_service_can_be_switched_on_without_confirmation():
    run = Recorder("", block("a.service", ActiveState="activating"))
    service = switch_service([make("a.service", guarded=True)], "x", on=True, confirmed=False, run=run)
    assert service.state == "starting"
    assert run.calls == [
        (("systemctl", "--user", "enable", "--now", "--", "a.service"), SWITCH_TIMEOUT_SECONDS),
        ((*SHOW_COMMAND, "a.service"), READ_TIMEOUT_SECONDS),
    ]


def test_an_unguarded_service_needs_no_confirmation_to_go_off():
    run = Recorder("", block("a.service"))
    switches = [make("b.service", id="b"), make("a.service", id="a")]
    assert switch_service(switches, "a", on=False, confirmed=False, run=run).id == "a"
    assert run.calls[0][0] == ("systemctl", "--user", "disable", "--now", "--", "a.service")
    assert run.calls[1][0][-1] == "a.service"


def test_a_guarded_service_that_is_not_confirmed_is_not_touched():
    run = Recorder()
    with pytest.raises(NotConfirmed):
        switch_service([make("a.service", guarded=True)], "x", on=False, confirmed=False, run=run)
    assert run.calls == []


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (CommandResult(5, "ignored", "  Job failed.\nSee the log. \n"), "Job failed.\nSee the log."),
        (CommandResult(4, "only here", " \n"), "systemctl ended with code 4"),
        (SourceError("systemctl timed out after 30 s"), "systemctl timed out after 30 s"),
    ],
)
def test_why_systemd_refused(answer, message):
    run = Recorder(answer)
    with pytest.raises(SwitchRefused) as caught:
        switch_service([make("a.service")], "x", on=True, confirmed=False, run=run)
    assert str(caught.value) == message
    assert len(run.calls) == 1


def test_the_state_cannot_be_read_after_switching():
    with pytest.raises(SourceError, match="^systemctl failed: "):
        switch_service(
            [make("a.service")], "x", on=True, confirmed=False, run=Recorder("", CommandResult(1, "", "gone"))
        )
