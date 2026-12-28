"""How busy the model server is, its speed now, and today's tokens.

llama.cpp counts finished work only: `tokens_predicted_total` stands still while a reply is written, often for
many minutes, and jumps when it ends. The replies in progress are in /slots, where `n_decoded` grows with every
token. So speed comes from the slots, and today's total is the counter plus the replies in progress.
`prompt_tokens_total` moves once per request, when the prompt has been read and the reply begins.

The counters start at zero again when the server restarts. `add_finished` keeps today's total across that.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from flight_deck.outside import Fetch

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
    raise NotImplementedError


def busy_slots(slots: Sequence[Mapping[str, Any]]) -> tuple[SlotWork, ...]:
    """The slots that are working, from the list that /slots returns:

        {"id": 0, "is_processing": true, "id_task": 17080, "n_prompt_tokens_processed": 173,
         "next_token": [{"n_decoded": 2840}]}

    A slot counts when `is_processing` is true. An idle slot has none of the other fields, or still shows those of
    its last request, which are already in the counters. A number that is absent is 0, also when `next_token` is an
    empty list or absent.
    """
    raise NotImplementedError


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
    raise NotImplementedError


def growth(before: Sequence[SlotWork], now: Sequence[SlotWork]) -> tuple[int, int]:
    """(output tokens, prompt tokens) that the busy slots of `now` have done since `before`.

    A request is recognised by its `task`, whichever slot it is in: one that was there before counts with the
    difference, a new one with all it has done so far. A request that has ended since `before` counts as nothing.
    Never negative.
    """
    raise NotImplementedError


class ModelReader:
    """Reads the model server again and again, and remembers the last sample to compare with.

    `saved` is what `totals` was when the program last ran, or None. `mode` returns "code" or "media".
    `active_model` is a file that holds the name of the profile in use; `profiles` is a folder with one
    NAME.env file per profile. One `read` runs at a time.
    """

    totals: DayTotals | None
    """The finished tokens of the day, as of the last `read`; `saved` before the first one."""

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
        raise NotImplementedError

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
        raise NotImplementedError
