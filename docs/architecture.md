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
  owner <-->|talks an idea through| deck
  deck <-->|one turn at a time| orchestrator[Orchestrator: the local model, read-only]
  deck -->|asks what last happened| recorder[Flight recorder]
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
  talks[("talks/*.json: one file per talk")]
  agent["orchestrator program: Qwen Code in a sandbox without network"]
  recorder["recorder program"]

  browser -->|"GET /api/state every 2 s"| service
  browser -->|"POST a switch, an idea or a message"| service
  service -->|"writes, then asks"| talks
  service -->|"prompt in, reply out"| agent
  service -->|"last --json"| recorder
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
| Talks | JSON, in a folder only the owner can read | Files | Nothing: written before the model is asked |
| Orchestrator program | Any program that reads a prompt and prints events, see `outside` | A child process per turn | The turn; it is asked again at the next start |
| Ideas | Markdown with a small header | Files in a folder that Claude Code also reads | Nothing: written with a temporary file and a rename |

The service listens on localhost only. From another device it is reached through an SSH forward or `tailscale serve`.

## Level 3: Components

```mermaid
flowchart TB
  main["__main__"] --> web & sampler & state & history & config
  main --> sources
  subgraph sources [Sources]
    gpu & model_server & host & queues & services & projects & news & claude_usage & ideas & log_book
  end
  main --> orchestrator & talks
  web --> talk_routes
  talk_routes --> orchestrator & talks
  orchestrator --> talks & ideas & outside
  talks & ideas --> files
  web --> guard
  web -->|types and errors| services & ideas
  sampler --> state & history
  state --> alerts
  history -->|day totals| model_server
  services -->|Switch| config
  gpu & model_server & services --> outside
  sources & alerts & state & outside --> reading
```

| Module | One job | Needs | Pure? |
|---|---|---|---|
| `reading` | The `Reading` type: a value with its time, or a reason why there is none | | yes |
| `outside` | The real doors to the outside: run a program, fetch a local URL, ask an agent, all with a time limit | `reading` | no |
| `config` | Load and check `switchboard.toml` and the paths | | yes, given the text |
| `gpu` | Turn nvidia-smi output into GPU numbers and who holds the memory | `outside`, `reading` | takes a `run` function |
| `model_server` | Tokens per second and today's totals from the server's slots and counters, across its restarts | `outside`, `reading` | takes a `fetch` function |
| `queues` | Progress of each nightshift queue | `reading` | reads files |
| `services` | State of each listed unit; switch one on or off | `config`, `outside`, `reading` | takes a `run` function |
| `host` | Uptime, load, memory, disk | `reading` | yes, given the text of /proc |
| `projects` | The project list and its ratings | `reading` | reads one file |
| `news` | Today's briefing items | `reading` | reads files |
| `claude_usage` | Tokens used by Claude Code today, read incrementally | `reading` | reads files |
| `files` | Write a file complete or not at all | | no |
| `log_book` | What last happened, from the flight recorder | `outside`, `reading` | takes a `run` function |
| `talks` | Keep talks as files; one change at a time | `files`, `reading` | writes files |
| `orchestrator` | Build the prompt, run a turn in the background, hand a finished brief to the idea box | `talks`, `ideas`, `outside` | takes an `ask` function |
| `talk_routes` | Which request about talks does what, and which error is which status | `orchestrator`, `talks` | yes, given the orchestrator |
| `ideas` | Save and list ideas; Claude or the owner closes them in the file | `files`, `reading` | writes files |
| `history` | Store samples and each day's token totals, answer "this number over the last N minutes" | `model_server` | writes SQLite |
| `alerts` | Turn a state into warnings, cautions and advisories | `reading` | yes |
| `state` | Ask every source at the same time, never let a failing or slow one hide the others, measure once a second at most | `alerts`, `reading` | takes functions |
| `sampler` | Every 10 s, take a state and store its numbers | `state`, `history` | no |
| `guard` | Decide whether a request may be answered at all: host, origin, header, size | | yes |
| `web` | HTTP: serve the panel, `/api/state`, `/api/history`, the switches and the idea box | `guard`, `services`, `ideas`, `reading` | takes functions |
| `__main__` | Command line: `serve`, `state`, `check-config`; the one place that puts the parts together | all of the above | no |

## Level 4: Code

**A reading is never shown stale.** Each source returns a value it has just measured or raises `SourceError` with a reason, and `state` turns either into a `Reading`: `ok` with a value and a time, or not ok with a reason. The panel draws a crossed-out instrument for a reading that is not ok or is older than its limit. This is how aircraft displays behave: no number is safer than an old one.

**A slow source.** Every source runs in a thread of its own and all share one limit of 1.5 s. One that is late is not ok this time and runs on; it is never started twice, because sources remember things between calls.

**Two places to count tokens.** The model server's counters move only when a reply is finished, and a reply can take many minutes. The replies in progress are in `/slots`. So speed is the growth of the slots since the last sample, and today's total is the finished tokens plus those of the replies in progress. A reply that ends between the two requests would be counted twice, so the counters are read before and after the slots until both agree.

**Counters that restart.** The model server counts tokens from zero after every restart. `model_server` keeps the last raw counts: when a new count is lower than the last one, the whole new count is added; otherwise only the difference is. The sampler stores the totals together with those raw counts, so a restart of the panel loses nothing either.

**Transcripts of a gigabyte.** `claude_usage` skips files last changed before today, finds the beginning of today in the others by reading backwards from the end, and after that reads only what was added.

**Switching a service**
```mermaid
stateDiagram-v2
  [*] --> off
  off --> starting: on
  starting --> on: active
  starting --> failed: exit
  on --> off: off (guarded ones need a second confirmation, those with a consequence a third)
  failed --> starting: on
```
"On" is `systemctl --user enable --now`, "off" is `disable --now`, so a switch keeps its position across a reboot.

**A talk's life**
```mermaid
stateDiagram-v2
  [*] --> thinking: the owner's first message
  thinking --> ready: a reply, or a problem that is shown
  ready --> thinking: the next message, or again
  ready --> writing: write the brief
  writing --> ready: a brief, or a problem that is shown
  ready --> sent: the owner sends the brief
```
The message is on disk before the model is asked. A turn that was cut off is asked again when the service starts, at most twice, then it goes back to the owner. The idea carries the talk's id in its last line, so sending twice, or losing power between the two files, makes one idea.

**The model has no hands.** It gets a prompt and returns text. The program that runs it gives it read-only files and no network. Only the owner's button moves a text on to Claude Code.

## Across all levels
- **Where state lives.** Nothing important lives here. The truth about services is in systemd, about tasks in the queue's git repository, about ideas in their files. The history database is for graphs only.
- **What comes in from outside.** Requests: only from the panel's own address, with a custom header, and only for ids in the switchboard. Feeds and transcripts: text is inserted as text, never as HTML.
- **When the power goes.** systemd starts the service again. Idea files are either complete or absent. SQLite may lose the last sample.
