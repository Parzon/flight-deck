# The contract between the panel and the service

Both sides are built against this page. `web/sample-state.json` is a complete example.

## GET /api/state
Every section is a reading: `{"ok": true, "at": "2026-12-29T00:30:00Z", "value": {...}}` or `{"ok": false, "at": ..., "why": "nvidia-smi timed out"}`.

| Section | `value` |
|---|---|
| `host` | `uptime_seconds, load_1m, cores, memory_used_mib, memory_total_mib, disk_free_gib, disk_total_gib` |
| `gpu` | `name, memory_used_mib, memory_total_mib, utilization_percent, temperature_c, power_watts, power_limit_watts, mode ("code" or "media"), holders: [{name, memory_mib}]` largest first |
| `model` | `id, profile, profiles: [..], slots_busy, slots_total, waiting, output_tokens_per_second, prompt_tokens_per_second, output_tokens_today, prompt_tokens_today` |
| `claude` | `output_tokens_today, input_tokens_today, cache_read_tokens_today, active_sessions` |
| `queues` | `[{name, done, total, stopped, running: null or {task, title, attempt, since}, blocked: [task ids], last_event_at}]`, running ones first |
| `services` | `[{id, title, purpose, group, state: "on" "off" "starting" "failed", guarded, since}]` in switchboard order |
| `news` | `{date, items: [{title, url, source, summary, score}]}` |
| `projects` | `[{id, title, status, verdict, feasibility, daily_use, cool, gpu_use}]` |
| `ideas` | `{open, latest: [{id, text, at, status}]}` newest first, at most 5 |
| `alerts` | `[{level: "warning" "caution" "advisory", code, text, since}]` worst first |

`now` and `version` are at the top level.

## GET /api/history?metric=NAME&minutes=N
`{"metric", "points": [[iso time, number or null], ...]}`, at most 240 points, evenly spaced; null where there is no data.
Metrics: `gpu.memory_used_mib`, `gpu.utilization_percent`, `gpu.temperature_c`, `gpu.power_watts`, `model.output_tokens_per_second`, `host.load_1m`.

## Requests that change something
All need the header `X-Flight-Deck: 1`, a JSON body, and the panel's own `Origin` and `Host`. Otherwise 403.

| Request | Body | Answers |
|---|---|---|
| `POST /api/services/ID` | `{"on": true}`; guarded services being switched off also need `"confirmed": true` | 200 with the service's new entry; 404 unknown id; 409 not confirmed; 502 systemd refused, with its message |
| `POST /api/ideas` | `{"text": "..."}`, 1 to 4,000 characters | 201 with the idea; the same text within a minute returns the same idea |
