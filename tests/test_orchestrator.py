import threading
import time
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from flight_deck.ideas import IdeaBox
from flight_deck.orchestrator import MOST_ATTEMPTS, MOST_BRIEF, MOST_HISTORY, Orchestrator, build_prompt
from flight_deck.reading import SourceError
from flight_deck.talks import BusyError, Message, Talk, TalkBox, TalkError

NOW = datetime(2026, 12, 29, 4, 0, tzinfo=UTC)


class Model:
    """Answers with the next of `replies`; an exception is raised. `hold` keeps it thinking."""

    def __init__(self, *replies):
        self.replies, self.prompts, self.hold = list(replies), [], threading.Event()
        self.hold.set()

    def __call__(self, prompt, watch):
        self.prompts.append(prompt)
        watch({"activity": "Reading README.md"})
        watch({"text": "so"})
        watch({"text": " far"})
        assert self.hold.wait(10)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def build(tmp_path):
    ideas = IdeaBox(tmp_path / "ideas")

    def make(*replies):
        model = Model(*replies)
        orchestrator = Orchestrator(
            TalkBox(tmp_path / "talks"),
            model,
            lambda: "7 Lamp | build",
            lambda text, marker: ideas.save_once(text, marker, NOW),
        )
        return orchestrator, model, ideas

    return make


def settled(orchestrator, talk_id):
    for _ in range(400):
        talk, live = orchestrator.look(talk_id)
        if live is None and talk.state in ("ready", "sent"):
            return talk
        time.sleep(0.01)
    raise AssertionError("the turn did not end")


def test_from_idea_to_the_idea_box(build):
    orchestrator, model, ideas = build("Which room?", "A lamp that listens.")
    talk = settled(orchestrator, orchestrator.start("a lamp").id)
    assert [message.text for message in talk.messages] == ["a lamp", "Which room?"]
    orchestrator.write_brief(talk.id)
    talk = settled(orchestrator, talk.id)
    assert talk.brief == "A lamp that listens." and len(talk.messages) == 2 and ideas.all() == ()
    assert "7 Lamp | build" in model.prompts[1] and "YOU: Which room?" in model.prompts[1]
    sent, idea = orchestrator.send(talk.id, "A lamp, edited")
    assert (sent.state, sent.brief, sent.idea_id) == ("sent", "A lamp, edited", idea.id)
    assert idea.text == f"A lamp, edited\n\nTalk: {talk.id}"


def test_sending_twice_makes_one_idea_also_after_a_power_cut_between_the_two_steps(build, tmp_path):
    orchestrator, _, ideas = build("ok")
    talk = settled(orchestrator, orchestrator.start("a lamp").id)
    _, idea = orchestrator.send(talk.id, "brief")
    assert orchestrator.send(talk.id, "brief")[1] == idea
    TalkBox(tmp_path / "talks").change(talk.id, lambda t: replace(t, state="ready", idea_id=None))
    assert orchestrator.send(talk.id, "brief, changed")[1] == idea
    assert len(ideas.all()) == 1


def test_what_can_be_seen_while_it_thinks(build):
    orchestrator, model, _ = build("done")
    model.hold.clear()
    talk = orchestrator.start("a lamp")
    for _ in range(200):
        if (live := orchestrator.look(talk.id)[1]) and live.text:
            break
        time.sleep(0.01)
    assert live.text == "so far"
    for call in (
        lambda: orchestrator.say(talk.id, "more"),
        lambda: orchestrator.write_brief(talk.id),
        lambda: orchestrator.send(talk.id, "x"),
    ):
        with pytest.raises(BusyError):
            call()
    orchestrator.start("another")
    with pytest.raises(BusyError):
        orchestrator.start("a third")
    assert len(orchestrator.talks()) == 2
    model.replies.append("done too")
    model.hold.set()
    settled(orchestrator, talk.id)


@pytest.mark.parametrize(
    "bad, why",
    [
        (SourceError("the model is off"), "the model is off"),
        ("  ", "said nothing"),
        (ValueError("secret"), "internal error"),
    ],
)
def test_a_failed_turn_keeps_the_text_and_can_be_tried_again(build, bad, why):
    orchestrator, _, _ = build(bad, "here I am")
    talk = settled(orchestrator, orchestrator.start("a lamp").id)
    assert why in talk.problem and "secret" not in talk.problem and len(talk.messages) == 1
    orchestrator.try_again(talk.id)
    talk = settled(orchestrator, talk.id)
    assert talk.problem is None and talk.messages[-1].text == "here I am"
    with pytest.raises(TalkError):
        orchestrator.try_again(talk.id)


def test_a_turn_cut_off_by_a_crash_goes_on_but_not_for_ever(build, tmp_path):
    box = TalkBox(tmp_path / "talks")
    cut, hopeless = box.start("a lamp"), box.start("a bomb of a question")
    box.change(cut.id, lambda t: replace(t, attempts=1))
    box.change(hopeless.id, lambda t: replace(t, attempts=MOST_ATTEMPTS))
    orchestrator, model, _ = build("back again")
    assert orchestrator.resume() == 1
    assert settled(orchestrator, cut.id).messages[-1].text == "back again"
    assert "stopped" in settled(orchestrator, hopeless.id).problem and len(model.prompts) == 1


def test_a_closed_talk_stays_closed_and_a_long_brief_is_cut(build):
    orchestrator, _, _ = build("ok", "x" * 9000)
    talk = settled(orchestrator, orchestrator.start("a lamp").id)
    orchestrator.write_brief(talk.id)
    assert len(settled(orchestrator, talk.id).brief) == MOST_BRIEF
    orchestrator.send(talk.id, "x" * MOST_BRIEF)
    for call in (lambda: orchestrator.say(talk.id, "more"), lambda: orchestrator.write_brief(talk.id)):
        with pytest.raises(TalkError):
            call()


def test_a_long_talk_keeps_its_beginning_and_its_end():
    messages = tuple(Message("owner" if n % 2 == 0 else "deck", f"<{n}>" + "x" * 3000, "") for n in range(20))
    prompt = build_prompt(Talk("i", "t", "", "", messages=messages), "facts", "GO")
    assert "<0>" in prompt and "<19>" in prompt and "<5>" not in prompt and "left out" in prompt
    assert len(prompt) < MOST_HISTORY + 4000 and prompt.endswith("GO")
