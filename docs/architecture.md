# Architecture

Four zoom levels (the C4 model). Stop reading when you know enough. Every diagram must be true today; parts that are planned and not built say so.

## Level 1: Context
One person runs a home server full of agents, models and scheduled jobs. Flight Deck is where that person sees all of it and switches parts on and off.

```mermaid
flowchart LR
  owner([Owner, on a Mac or iPhone])
  deck[Flight Deck]
  services[Services and scheduled jobs]
  model[Local language model]
  queue[Overnight coding queue]
  briefing[Morning briefing]
  claude([Claude Code])

  owner -->|looks, switches, writes ideas| deck
  deck -->|starts and stops| services
  deck -->|reads load and tokens| model
  deck -->|reads progress| queue
  deck -->|reads today's items| briefing
  claude -->|picks up ideas| deck
```

What it is not: it does not run the jobs, hold secrets, or run commands typed by anyone. If Flight Deck is down, everything else keeps working.

## Level 2: Containers

```mermaid
flowchart TB
  browser["Panel (HTML, CSS, JavaScript; no build step)"]
  service["Deck service (Python, 127.0.0.1:9940)"]
  history[("history.sqlite3: samples and daily totals")]
  registry[("switchboard.toml: what may be switched")]
  ideas[("ideas/*.md: one file per idea")]
  systemd["systemd user manager"]
  llm["llama.cpp server, 127.0.0.1:9931"]
  smi["nvidia-smi"]
  queues[("nightshift queue folders")]
  outbox[("briefing outbox folders")]
  transcripts[("Claude Code transcripts")]
  claude([Claude Code])

  browser -->|"GET /api/state every 2 s"| service
  browser -->|"POST a switch or an idea"| service
  service --> history
  service -->|reads| registry
  service -->|writes| ideas
  service -->|"show, enable, disable"| systemd
  service -->|"/health, /slots, /metrics"| llm
  service --> smi
  service -->|reads| queues
  service -->|reads| outbox
  service -->|"reads token counts only"| transcripts
  claude -->|"reads and marks as taken"| ideas
```

| Container | Technology | Runs as | Lost if it dies |
|---|---|---|---|
| Panel | One HTML page, one script, one stylesheet, self-hosted fonts | A browser tab or home-screen app | Nothing |
| Deck service | Python 3.12, standard library only | systemd user unit `flight-deck` | Up to 10 s of samples |
| History | SQLite in WAL mode | A file | Graphs start again; no other effect |
| Switchboard | TOML, edited by the owner | A file | The panel shows no switches |
| Ideas | Markdown with a small header | Files in a folder that Claude Code also reads | Nothing: written with a temporary file and a rename |

The service listens on localhost only. From another device it is reached through an SSH forward or `tailscale serve`.

## Level 3: Components

```mermaid
flowchart TB
  main["__main__"] --> web
  main --> sampler
  web --> state
  web --> ideas
  web --> services
  sampler --> state
  sampler --> history
  state --> gpu & model_server & queues & services & host & projects & news & claude_usage & ideas & alerts
  gpu & model_server & queues & services & host & projects & news & claude_usage & ideas & history & alerts & state --> reading
  main --> config
```

| Module | One job | Needs | Pure? |
|---|---|---|---|
| `reading` | The `Reading` type: a value with its time, or a reason why there is none | | yes |
| `outside` | The two real doors to the outside: run a program, fetch a local URL, both with a time limit | `reading` | no |
| `config` | Load and check `switchboard.toml` and the paths | | yes, given the text |
| `gpu` | Turn nvidia-smi output into GPU numbers and who holds the memory | `reading` | yes, given the output |
| `model_server` | Tokens per second and today's totals from the server's counters, across its restarts | `reading` | yes, given two samples |
| `queues` | Progress of each nightshift queue | `reading` | reads files |
| `services` | State of each listed unit; switch one on or off | `reading` | takes a `run` function |
| `host` | Uptime, load, memory, disk | `reading` | yes, given the text of /proc |
| `projects` | The project list and its ratings | `reading` | reads one file |
| `news` | Today's briefing items | `reading` | reads files |
| `claude_usage` | Tokens used by Claude Code today, read incrementally | `reading` | reads files |
| `ideas` | Save, list and close ideas | `reading` | writes files |
| `history` | Store samples, answer "this number over the last N minutes" | `reading` | writes SQLite |
| `alerts` | Turn a state into warnings, cautions and advisories | `reading` | yes |
| `state` | Ask every source, never let one failure hide the others | all of the above | takes functions |
| `sampler` | Every 10 s, take a state and store its numbers | `state`, `history` | no |
| `web` | HTTP: serve the panel, `/api/state`, `/api/history`, the switches; refuse foreign requests | `state`, `services`, `ideas` | no |
| `__main__` | Command line: `serve`, `state`, `check-config` | `web`, `sampler`, `config` | no |

## Level 4: Code

**A reading is never shown stale.** Each source returns a `Reading`: `ok` with a value and a time, or not ok with a reason. The panel draws a crossed-out instrument for a reading that is not ok or is older than its limit. This is how aircraft displays behave: no number is safer than an old one.

**Counters that restart.** The model server counts tokens from zero after every restart. `model_server` keeps the last raw count: when a new count is lower than the last one, the whole new count is added; otherwise only the difference is.

**Switching a service**
```mermaid
stateDiagram-v2
  [*] --> off
  off --> starting: on
  starting --> on: active
  starting --> failed: exit
  on --> off: off (guarded ones need a second confirmation)
  failed --> starting: on
```
"On" is `systemctl --user enable --now`, "off" is `disable --now`, so a switch keeps its position across a reboot.

## Across all levels
- **Where state lives.** Nothing important lives here. The truth about services is in systemd, about tasks in the queue's git repository, about ideas in their files. The history database is for graphs only.
- **What comes in from outside.** Requests: only from the panel's own address, with a custom header, and only for ids in the switchboard. Feeds and transcripts: text is inserted as text, never as HTML.
- **When the power goes.** systemd starts the service again. Idea files are either complete or absent. SQLite may lose the last sample.
