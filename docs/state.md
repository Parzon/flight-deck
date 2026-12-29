# The contract between the panel and the service

Both sides are built against this page. `web/sample-state.json` is a complete example.

## GET /api/state
Every section is a reading: `{"ok": true, "at": "2026-12-29T00:30:00Z", "value": {...}}` or `{"ok": false, "at": ..., "why": "nvidia-smi timed out"}`.

| Section | `value` |
|---|---|
| `host` | `uptime_seconds, load_1m, cores, memory_used_mib, memory_total_mib, disk_free_gib, disk_total_gib` |
| `gpu` | `name, memory_used_mib, memory_total_mib, utilization_percent, temperature_c, power_watts, power_limit_watts, mode ("code" or "media"), holders: [{name, memory_mib}]` largest first |
| `model` | `id, profile, profiles: [..], slots_busy, slots_total, waiting, output_tokens_per_second, prompt_tokens_per_second, output_tokens_today, prompt_tokens_today`; not ok while the GPU is in media mode |
| `claude` | `output_tokens_today, input_tokens_today, cache_read_tokens_today, active_sessions`; input includes what was written to the cache; a session is active for 5 minutes after its last message |
| `queues` | `[{name, done, total, stopped, running: null or {task, title, attempt, since}, blocked: [task ids], last_event_at, problem}]`, running ones first; `problem` is null, or says why the queue's own files cannot be read |
| `services` | `[{id, title, purpose, group, state: "on" "off" "starting" "failed", guarded, since, next_run_at, note}]` in switchboard order; `next_run_at` is for timers and null for everything else; `note` is null or adds to the state: "not installed", "keeps restarting" |
| `news` | `{date, items: [{title, url, source, summary, score}]}`, today's or yesterday's; `url` always starts with http:// or https:// |
| `projects` | `[{id, title, status, verdict, feasibility, daily_use, cool, gpu_use}]`, ratings 1 to 5 |
| `ideas` | `{open, latest: [{id, text, at, status}]}` newest first, at most 5 |
| `log` | `[{name, title, state: "running" "ok" "failed" "interrupted", started_at, ended_at, summary}]` newest first, at most 40, up to 15 s old; only when the switchboard names a recorder |
| `alerts` | `[{level: "warning" "caution" "advisory", code, text, since}]` worst first |

`now` and `version` are at the top level. The value is at most 1 s old, however many panels ask.

These can be null although the section is ok: in `gpu` everything but the name, the memory and the mode; in `model` the profile and the two speeds (nothing to compare with yet; a speed is 0, not null, when no slot is busy); `since`, `last_event_at`, a news `score`, a project's `verdict` and ratings.

The two speeds are what the busy slots have done since the last sample. `output_tokens_today` counts finished replies and those in progress, each once.

Alert codes: `gpu-memory`, `gpu-temperature`, `disk-low`, `model-down`, `service-failed:ID`, `queue-stopped:NAME`, `source:SECTION`.

## GET /api/history?metric=NAME&minutes=N
`{"metric", "points": [[iso time, number or null], ...]}`, at most 240 points, evenly spaced; null where there is no data. `minutes` is 60 when absent and at most 20160 (14 days). 400 for a name that is not listed here or a number out of range.
Metrics: `gpu.memory_used_mib`, `gpu.utilization_percent`, `gpu.temperature_c`, `gpu.power_watts`, `model.output_tokens_per_second`, `host.load_1m`.

## Requests that change something
All need the header `X-Flight-Deck: 1`, and the panel's own `Origin` and `Host`; otherwise 403. The body is `application/json` (otherwise 415) with a `Content-Length` (411) of at most 64 KiB (413). A body that is not what the table says is 400.

| Request | Body | Answers |
|---|---|---|
| `POST /api/services/ID` | `{"on": true}`; guarded services being switched off also need `"confirmed": true`, and those with a `consequence` also `"understood": true` | 200 with the service's new entry; 404 unknown id; 409 not confirmed; 409 `{"error": "what will happen", "needs": "understood"}`: show the text, and send it again with `"understood": true` when the owner still wants it; 502 systemd refused, with its message. Switching off can take up to 30 s |
| `POST /api/ideas` | `{"text": "..."}`, 1 to 4,000 characters | 201 with the idea; the same text within a minute returns the same idea |
| `POST /api/talks` | `{"text": "..."}` | 201 with the new talk |
| `POST /api/talks/ID` | `{"text": "..."}` | 200 with the talk; 409 while an answer is being written |
| `POST /api/talks/ID/brief` | `{}` | 200; the brief appears in the talk |
| `POST /api/talks/ID/retry` | `{}` | 200; asks again after a failure |
| `POST /api/talks/ID/idea` | `{"text": "the brief"}`, 1 to 3,900 characters | 201 with `{talk, idea}`; twice gives the same idea |

`GET /api/talks` is `{enabled, talks: [{id, title, state, changed_at}]}`. `GET /api/talks/ID` is the talk: `{id, title, started_at, changed_at, state: "ready" "thinking" "writing" "sent", messages: [{who: "owner" "deck", text, at}], brief, idea_id, problem, attempts, live: null or {text, activity}}`.

Every error is JSON: `{"error": "a sentence for the owner"}`. Each `GET` can also be a `HEAD`. A wrong `Host` is 403 for every request.
