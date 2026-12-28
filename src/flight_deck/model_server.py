"""How busy the model server is, its speed now, and today's tokens.

llama.cpp counts finished work only: `tokens_predicted_total` stands still while a reply is written, often for
many minutes, and jumps when it ends. The replies in progress are in /slots, where `n_decoded` grows with every
token. So speed comes from the slots, and today's total is the counter plus the replies in progress.
`prompt_tokens_total` moves once per request, when the prompt has been read and the reply begins.

The counters start at zero again when the server restarts. `add_finished` keeps today's total across that.
"""

import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from flight_deck.outside import Fetch
from flight_deck.reading import SourceError

TIMEOUT_SECONDS = 0.5
MOST_TRIES = 3
LONGEST_GAP_SECONDS = 60
"""Two samples further apart than this say nothing about the speed now."""

OUTPUT_COUNTER = "llamacpp:tokens_predicted_total"
PROMPT_COUNTER = "llamacpp:prompt_tokens_total"
WAITING_GAUGE = "llamacpp:requests_deferred"


@dataclass(frozen=True)
class ModelServer:
    """The numbers of the panel's model section. A speed is None when there is nothing to compare with yet."""

    id: str
    profile: str | None
    profiles: tuple[str, ...]
    slots_busy: int
    slots_total: int
    waiting: int
    output_tokens_per_second: float | None
    prompt_tokens_per_second: float | None
    output_tokens_today: int
    prompt_tokens_today: int


@dataclass(frozen=True)
class DayTotals:
    """Finished tokens of one local day, and the raw counters they were last brought up to date with."""

    day: date
    output_tokens: int
    prompt_tokens: int
    output_counter: int
    prompt_counter: int


@dataclass(frozen=True)
class SlotWork:
    """What a busy slot has done for the request it is working on."""

    task: int
    prompt_tokens: int
    output_tokens: int


def parse_metrics(text: str) -> dict[str, float]:
    """The values of a Prometheus text page, by name.

        # TYPE llamacpp:prompt_tokens_total counter
        llamacpp:prompt_tokens_total 21988

    Comment lines, blank lines, lines with labels ("name{reason=...} 0") and lines whose value is not a number are
    left out. Large values can be written as 1.23457e+06.
    """
    values: dict[str, float] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split()
        if len(parts) != 2:
            continue
        name, raw_value = parts
        if "{" in name:
            continue
        try:
            value = float(raw_value)
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        values[name] = value
    return values


def busy_slots(slots: Sequence[Mapping[str, Any]]) -> tuple[SlotWork, ...]:
    """The slots that are working, from the list that /slots returns:

        {"id": 0, "is_processing": true, "id_task": 17080, "n_prompt_tokens_processed": 173,
         "next_token": [{"n_decoded": 2840}]}

    A slot counts when `is_processing` is true. An idle slot has none of the other fields, or still shows those of
    its last request, which are already in the counters. A number that is absent is 0, also when `next_token` is an
    empty list or absent.
    """
    result: list[SlotWork] = []
    for slot in slots:
        if not slot.get("is_processing"):
            continue
        result.append(
            SlotWork(
                task=_number_or_zero(slot.get("id_task")),
                prompt_tokens=_number_or_zero(slot.get("n_prompt_tokens_processed")),
                output_tokens=_decoded_or_zero(slot.get("next_token")),
            )
        )
    return tuple(result)


def add_finished(totals: DayTotals | None, output_counter: int, prompt_counter: int, day: date) -> DayTotals:
    """Bring the day's totals up to date with the counters just read. `day` is the owner's local day now.

      - No totals yet (the first run ever): the total is 0 and the counters are remembered. What the server had
        counted before cannot be dated, so it is not today's.
      - Neither counter is lower than last time: each grew by the difference.
      - Either counter is lower: the server has restarted, so both began again at zero, and each grew by its whole
        new value.
      - `day` differs from the day of `totals`: start from 0 and add only this growth.

    Calling it again with the same counters and day changes nothing.
    """
    if totals is None:
        return DayTotals(
            day=day,
            output_tokens=0,
            prompt_tokens=0,
            output_counter=output_counter,
            prompt_counter=prompt_counter,
        )
    if output_counter < totals.output_counter or prompt_counter < totals.prompt_counter:
        output_growth = output_counter
        prompt_growth = prompt_counter
    else:
        output_growth = output_counter - totals.output_counter
        prompt_growth = prompt_counter - totals.prompt_counter
    if totals.day == day:
        base_output = totals.output_tokens
        base_prompt = totals.prompt_tokens
    else:
        base_output = 0
        base_prompt = 0
    return DayTotals(
        day=day,
        output_tokens=base_output + output_growth,
        prompt_tokens=base_prompt + prompt_growth,
        output_counter=output_counter,
        prompt_counter=prompt_counter,
    )


def growth(before: Sequence[SlotWork], now: Sequence[SlotWork]) -> tuple[int, int]:
    """(output tokens, prompt tokens) that the busy slots of `now` have done since `before`.

    A request is recognised by its `task`, whichever slot it is in: one that was there before counts with the
    difference, a new one with all it has done so far. A request that has ended since `before` counts as nothing.
    Never negative.
    """
    before_by_task = {work.task: work for work in before}
    output_total = 0
    prompt_total = 0
    for work in now:
        previous = before_by_task.get(work.task)
        if previous is None:
            output_total += max(0, work.output_tokens)
            prompt_total += max(0, work.prompt_tokens)
        else:
            output_total += max(0, work.output_tokens - previous.output_tokens)
            prompt_total += max(0, work.prompt_tokens - previous.prompt_tokens)
    return output_total, prompt_total


class ModelReader:
    """Reads the model server again and again, and remembers the last sample to compare with.

    `saved` is what `totals` was when the program last ran, or None. `mode` returns "code" or "media".
    `active_model` is a file that holds the name of the profile in use; `profiles` is a folder with one
    NAME.env file per profile. One `read` runs at a time.
    """

    totals: DayTotals | None
    """The finished tokens of the day, as of the last `read`; `saved` before the first one."""

    _last_sample: tuple[datetime, tuple[SlotWork, ...]] | None

    def __init__(
        self,
        fetch: Fetch,
        url: str,
        time_zone: ZoneInfo,
        *,
        saved: DayTotals | None,
        mode: Callable[[], str],
        active_model: Path,
        profiles: Path,
    ) -> None:
        self._fetch = fetch
        self._url = url.rstrip("/")
        self._time_zone = time_zone
        self._mode = mode
        self._active_model = active_model
        self._profiles = profiles
        self.totals = saved
        self._last_sample = None

    def read(self, now: datetime) -> ModelServer:
        """Take a sample at `now` (timezone-aware) and compare it with the last one. Updates `totals`.

        Fetches `url`/v1/models once, then `url`/metrics, `url`/slots and `url`/metrics again, each with
        TIMEOUT_SECONDS. If OUTPUT_COUNTER differs between the two metrics pages, a reply ended in between and could
        be counted twice or not at all: /slots and /metrics are fetched again until two metrics pages in a row
        agree, at most MOST_TRIES times /slots in all. The last slots and the last metrics are used.

          id                        data[0].id of /v1/models
          profile                   the text of `active_model` without white space around it; None if the file is
                                    absent or blank
          profiles                  the names in `profiles` without ".env", sorted; empty if there is no folder
          slots_busy, slots_total   counted from /slots
          waiting                   WAITING_GAUGE, 0 if absent
          output_tokens_today       `add_finished` for the local day of `now`, plus the output tokens of the
                                    requests in progress
          prompt_tokens_today       `add_finished` only
          output_tokens_per_second  `growth` divided by the seconds since the last sample, rounded to one decimal;
          prompt_tokens_per_second  0 when no slot is busy; None when a slot is busy but there was no sample yet, or
                                    it was not earlier than `now`, or more than LONGEST_GAP_SECONDS earlier

        Raises SourceError when `mode` says "media", without fetching anything: the model is off on purpose. Also
        when a fetch fails, and when an answer is not what it should be: not JSON, no model, or a counter absent. A
        call that raises changes neither `totals` nor the sample to compare with.
        """
        if self._mode() == "media":
            raise SourceError("media mode: the model is off on purpose")
        model_id = _model_id_from(self._json("v1/models"))
        slots_total, busy, output_counter, prompt_counter, waiting = self._slots_and_metrics()
        profile = self._read_profile()
        profiles = self._read_profiles()
        local_day = now.astimezone(self._time_zone).date()
        new_totals = add_finished(self.totals, output_counter, prompt_counter, local_day)
        output_speed, prompt_speed = self._speeds(now, busy)
        result = ModelServer(
            id=model_id,
            profile=profile,
            profiles=profiles,
            slots_busy=len(busy),
            slots_total=slots_total,
            waiting=waiting,
            output_tokens_per_second=output_speed,
            prompt_tokens_per_second=prompt_speed,
            output_tokens_today=new_totals.output_tokens + sum(work.output_tokens for work in busy),
            prompt_tokens_today=new_totals.prompt_tokens,
        )
        self.totals = new_totals
        self._last_sample = (now, busy)
        return result

    def _text(self, path: str) -> str:
        """The body of `url`/`path`, fetched with TIMEOUT_SECONDS."""
        return self._fetch(f"{self._url}/{path}", TIMEOUT_SECONDS)

    def _json(self, path: str) -> Any:
        """The JSON answer of `url`/`path`, or SourceError when it is not JSON."""
        try:
            return json.loads(self._text(path))
        except json.JSONDecodeError as error:
            raise SourceError(f"{path} answer is not JSON: {error}") from error

    def _slots_and_metrics(self) -> tuple[int, tuple[SlotWork, ...], int, int, int]:
        """(slots_total, busy slots, output counter, prompt counter, waiting) from agreeing metrics pages."""
        previous_output, _previous_prompt = _required_counters(parse_metrics(self._text("metrics")))
        attempts = 0
        slots_raw: list[Mapping[str, Any]] = []
        metrics: dict[str, float] = {}
        output_counter = 0
        prompt_counter = 0
        while attempts < MOST_TRIES:
            slots_raw = _parse_slots(self._json("slots"))
            metrics = parse_metrics(self._text("metrics"))
            output_counter, prompt_counter = _required_counters(metrics)
            attempts += 1
            if output_counter == previous_output:
                break
            previous_output = output_counter
        waiting = int(metrics.get(WAITING_GAUGE, 0.0))
        return len(slots_raw), busy_slots(slots_raw), output_counter, prompt_counter, waiting

    def _read_profile(self) -> str | None:
        """The stripped text of the active-model file, or None when it is absent, blank or unreadable."""
        try:
            text = self._active_model.read_text()
        except (OSError, UnicodeDecodeError):
            return None
        stripped = text.strip()
        return stripped if stripped else None

    def _read_profiles(self) -> tuple[str, ...]:
        """The profile names in the profiles folder, without ".env" and sorted; empty when there is no folder."""
        try:
            entries = list(self._profiles.iterdir())
        except OSError:
            return ()
        names = [
            entry.name[: -len(".env")]
            for entry in entries
            if entry.name.endswith(".env") and len(entry.name) > len(".env")
        ]
        return tuple(sorted(names))

    def _speeds(self, now: datetime, busy: tuple[SlotWork, ...]) -> tuple[float | None, float | None]:
        """(output, prompt) tokens per second from the last sample, or 0/None as the contract says."""
        if not busy:
            return 0.0, 0.0
        if self._last_sample is None:
            return None, None
        previous_at, previous_busy = self._last_sample
        gap_seconds = (now - previous_at).total_seconds()
        if gap_seconds <= 0 or gap_seconds > LONGEST_GAP_SECONDS:
            return None, None
        output_growth, prompt_growth = growth(previous_busy, busy)
        return round(output_growth / gap_seconds, 1), round(prompt_growth / gap_seconds, 1)


def _number_or_zero(value: Any) -> int:
    """`value` as a whole number, or 0 when it is absent or not a finite number."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    if isinstance(value, float) and not math.isfinite(value):
        return 0
    return int(value)


def _decoded_or_zero(next_token: Any) -> int:
    """The `n_decoded` of the first entry of `next_token`, or 0 when there is none."""
    if isinstance(next_token, Mapping):
        return _number_or_zero(next_token.get("n_decoded"))
    if not isinstance(next_token, Sequence) or isinstance(next_token, str | bytes):
        return 0
    if not next_token:
        return 0
    first = next_token[0]
    if not isinstance(first, Mapping):
        return 0
    return _number_or_zero(first.get("n_decoded"))


def _model_id_from(value: Any) -> str:
    """`data[0].id` of a /v1/models answer, or SourceError when there is no model."""
    if not isinstance(value, Mapping):
        raise SourceError("no model: /v1/models answer is not an object")
    data = value.get("data")
    if not isinstance(data, list) or not data:
        raise SourceError("no model in /v1/models answer")
    first = data[0]
    if not isinstance(first, Mapping):
        raise SourceError("no model in /v1/models answer")
    model_id = first.get("id")
    if not isinstance(model_id, str) or not model_id.strip():
        raise SourceError("no model id in /v1/models answer")
    return model_id


def _parse_slots(value: Any) -> list[Mapping[str, Any]]:
    """A /slots answer as a list of objects, or SourceError when it has another shape."""
    if not isinstance(value, list):
        raise SourceError("/slots answer is not a list")
    slots: list[Mapping[str, Any]] = []
    for entry in value:
        if not isinstance(entry, Mapping):
            raise SourceError("/slots answer holds a slot that is not an object")
        slots.append(entry)
    return slots


def _required_counters(metrics: dict[str, float]) -> tuple[int, int]:
    """(output counter, prompt counter) from a metrics page, or SourceError when one is absent."""
    return _counter_value(metrics, OUTPUT_COUNTER), _counter_value(metrics, PROMPT_COUNTER)


def _counter_value(metrics: dict[str, float], name: str) -> int:
    """The whole-number value of counter `name`, or SourceError when it is absent."""
    if name not in metrics:
        raise SourceError(f"counter {name} absent from /metrics")
    return int(metrics[name])
