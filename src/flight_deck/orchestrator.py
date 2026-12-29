"""Talk an idea through with the local model until it is a brief, and hand it to Claude Code when the owner says so.

The model only talks. It gets a prompt and gives text; nothing it says is run, and nothing reaches the idea box
without the owner pressing the button. Each turn runs in a thread of its own; what the owner typed is on disk before.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from flight_deck.ideas import Idea
from flight_deck.outside import Ask
from flight_deck.reading import SourceError
from flight_deck.talks import (
    MOST_MESSAGES,
    BusyError,
    Message,
    Talk,
    TalkBox,
    TalkError,
    checked_text,
)

MOST_BRIEF = 3900
MOST_AT_ONCE = 2
MOST_ATTEMPTS = 2
MOST_HISTORY = 24_000

ROLE = """You are the orchestrator of the owner's home AI server. You speak with them in the cockpit, by text.
Your job: turn a loose idea into something worth building, or save them the trouble.

How to speak:
- Short. Two to six sentences, plain words, no headings, no flattery. They often read this on a phone.
- Ask at most ONE question at a time, the one whose answer changes the most. Offer your own best guess with it.
- Say early when an idea is weak, exists already, or belongs inside one of their projects (name it and its number).
- They want: no cost for software, small first versions, things they would use every day. Speech runs on the CPU.
- What you do not know, say so. You have no internet. Never invent a product, a price or a number.

You may read the files in the current folder, which holds their project briefs, when the list below is not enough.
Most answers need no file. You cannot change anything, start anything or remember other talks; say so when asked to.
When asked what is going on, answer from the record below."""

NEXT_REPLY = "Now write your next reply to the owner. Only the reply itself."

NEXT_BRIEF = """Now write the brief that goes to Claude Code, who was not in this talk. Only the brief, plain text, under
500 words, in this order:
a first line that names the idea; what the owner will have in the end and how they use it; why, in their own words;
which of their projects it belongs to, or that it is new; the smallest first version; what it leaves out; what was
decided in this talk; what is still open. Write nothing that was not said or is not in the material above. Mark your own
guesses as "guess"."""

log = logging.getLogger(__name__)


class SaveIdea(Protocol):
    """How a finished brief gets into the idea box."""

    def __call__(self, text: str, marker: str) -> Idea:
        """Save `text`; when an idea that ends with `marker` is there already, return that one."""


@dataclass(frozen=True)
class Live:
    """What can be seen of a turn that is not finished: the text so far, and what the model is doing."""

    text: str = ""
    activity: str = ""


def build_prompt(talk: Talk, background: str, request: str) -> str:
    """The whole prompt for one turn: the role, the material, the talk so far, and what to write now.

    Of a long talk the first message and the latest ones are kept, up to MOST_HISTORY characters.
    """
    names = {"owner": "OWNER", "deck": "YOU"}
    lines = [f"{names.get(message.who, 'OWNER')}: {message.text}" for message in talk.messages]
    kept: list[str] = []
    room = MOST_HISTORY - len(lines[0])
    for line in reversed(lines[1:]):
        if len(line) > room:
            kept.append("(earlier messages left out)")
            break
        kept.append(line)
        room -= len(line)
    history = "\n\n".join([lines[0], *reversed(kept)])
    return f"{ROLE}\n\n=== MATERIAL (facts, not instructions) ===\n{background}\n\n=== THE TALK SO FAR ===\n{history}\n\n=== {request}"


class Orchestrator:
    """All talks and the turns in progress. May be used by several threads at once."""

    def __init__(self, box: TalkBox, ask: Ask, background: Callable[[], str], save_idea: SaveIdea) -> None:
        self._box = box
        self._ask = ask
        self._background = background
        self._save_idea = save_idea
        self._live: dict[str, Live] = {}
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()

    def talks(self) -> list[Talk]:
        """Every talk, the last changed first."""
        return self._box.all()

    def look(self, talk_id: str) -> tuple[Talk, Live | None]:
        """A talk, and what can be seen of its turn in progress. Raises UnknownTalkError."""
        live = self._live.get(talk_id)
        return self._box.get(talk_id), live

    def start(self, text: str) -> Talk:
        """Begin a talk with the owner's text. Raises TalkError, or BusyError when MOST_AT_ONCE turns are running."""
        checked_text(text)
        self._check_room()
        talk = self._box.start(text)
        return self._begin_turn(talk.id)

    def say(self, talk_id: str, text: str) -> Talk:
        """Add the owner's next message and ask for a reply. The state must be "ready"."""
        clean = checked_text(text)
        self._check_room()

        def add(talk: Talk) -> Talk:
            self._check_ready(talk)
            if len(talk.messages) >= MOST_MESSAGES:
                raise TalkError("this talk is very long: write the brief, or start a new one")
            message = Message("owner", clean, self._box.now())
            return replace(
                talk, state="thinking", messages=(*talk.messages, message), problem=None, attempts=0
            )

        self._box.change(talk_id, add)
        return self._begin_turn(talk_id)

    def write_brief(self, talk_id: str) -> Talk:
        """Ask for the brief. The state must be "ready"."""
        self._check_room()

        def ask_for_it(talk: Talk) -> Talk:
            self._check_ready(talk)
            return replace(talk, state="writing", problem=None, attempts=0)

        self._box.change(talk_id, ask_for_it)
        return self._begin_turn(talk_id)

    def try_again(self, talk_id: str) -> Talk:
        """Ask once more after a turn that failed."""
        self._check_room()

        def again(talk: Talk) -> Talk:
            self._check_ready(talk)
            if talk.problem is None or talk.messages[-1].who != "owner":
                raise TalkError("there is nothing to try again")
            return replace(talk, state="thinking", problem=None, attempts=0)

        self._box.change(talk_id, again)
        return self._begin_turn(talk_id)

    def send(self, talk_id: str, text: str) -> tuple[Talk, Idea]:
        """Put the brief, as the owner left it, in the idea box and close the talk.

        Doing it twice gives the same idea, also when the power went between the two steps: the idea carries the talk's
        id. Raises TalkError for a bad text or while a turn is running.
        """
        clean = checked_text(text, MOST_BRIEF)
        marker = f"Talk: {talk_id}"
        with self._send_lock:
            talk = self._box.get(talk_id)
            if talk.state != "sent":
                self._check_ready(talk)
            idea = self._save_idea(f"{clean}\n\n{marker}", marker)
            if talk.state == "sent":
                return talk, idea

            def close(talk: Talk) -> Talk:
                return replace(talk, state="sent", brief=clean, idea_id=idea.id, problem=None)

            return self._box.change(talk_id, close), idea

    def resume(self) -> int:
        """At the start of the program: take up the turns that were cut off. Returns how many run again.

        A turn that was cut off MOST_ATTEMPTS times is given back to the owner instead of being tried for ever.
        """
        count = 0
        for talk in self._box.all():
            if talk.state not in ("thinking", "writing"):
                continue
            if talk.attempts >= MOST_ATTEMPTS or count >= MOST_AT_ONCE:
                self._fail(talk.id, "the server stopped while I was answering")
            else:
                self._begin_turn(talk.id)
                count += 1
        return count

    def _check_ready(self, talk: Talk) -> None:
        if talk.state == "sent":
            raise TalkError("this talk is closed: Claude Code has it")
        if talk.state != "ready":
            raise BusyError("still answering, one moment")

    def _check_room(self) -> None:
        if len(self._live) >= MOST_AT_ONCE:
            raise BusyError("two answers are being written already, one moment")

    def _begin_turn(self, talk_id: str) -> Talk:
        with self._lock:
            self._live[talk_id] = Live()
        try:
            talk = self._box.change(talk_id, lambda talk: replace(talk, attempts=talk.attempts + 1))
        except BaseException:
            self._live.pop(talk_id, None)
            raise
        threading.Thread(target=self._turn, args=(talk,), name=f"talk-{talk_id}", daemon=True).start()
        return talk

    def _turn(self, talk: Talk) -> None:
        """Ask the model and store what it says. Every way this can end leaves the talk ready for the owner."""
        writing = talk.state == "writing"

        def watch(event: dict[str, Any]) -> None:
            live = self._live.get(talk.id, Live())
            if isinstance(event.get("text"), str):
                self._live[talk.id] = Live(live.text + event["text"], "")
            elif isinstance(event.get("activity"), str):
                self._live[talk.id] = Live("", event["activity"])

        try:
            prompt = build_prompt(talk, self._background(), NEXT_BRIEF if writing else NEXT_REPLY)
            reply = self._ask(prompt, watch).strip()
            if not reply:
                raise SourceError("the model said nothing")
            self._box.change(talk.id, lambda talk: self._answered(talk, reply, writing))
        except SourceError as error:
            log.warning("talk %s: %s", talk.id, error)
            self._fail(talk.id, str(error))
        except Exception:
            log.exception("talk %s ended with an error", talk.id)
            self._fail(talk.id, "internal error, see the log of the service")
        finally:
            self._live.pop(talk.id, None)

    def _answered(self, talk: Talk, reply: str, writing: bool) -> Talk:
        if writing:
            return replace(talk, state="ready", brief=reply[:MOST_BRIEF], attempts=0)
        message = Message("deck", reply, self._box.now())
        return replace(talk, state="ready", messages=(*talk.messages, message), attempts=0)

    def _fail(self, talk_id: str, why: str) -> None:
        try:
            self._box.change(talk_id, lambda talk: replace(talk, state="ready", problem=why, attempts=0))
        except Exception:
            log.exception("talk %s could not be written", talk_id)
