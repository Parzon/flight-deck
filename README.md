# Flight Deck

A cockpit for a home AI server. One page shows what the GPU, the language model, the agents and the scheduled jobs are doing, switches them on and off, and lets you talk an idea through with your own model until it is ready for a coding agent.

![The panel: tapes, artificial horizon, engine dials, a flight plan of coding queues, guarded switches and an idea box](docs/images/cockpit.png)

![The talk: a globe that shows what the model is doing, the conversation, and the brief it wrote](docs/images/talk.png)

**Status:** in daily use on one machine (Linux, one NVIDIA GPU, llama.cpp). The pictures show sample data.

## What the instruments mean

| Instrument | Shows |
|---|---|
| Speed tape | Tokens per second from the local model, live |
| Artificial horizon | GPU load |
| Altitude tape | GPU memory, with an amber and a red band |
| Heading strip | The hours of the day, with scheduled jobs as waypoints |
| Engine dials | GPU temperature and power |
| Message list and master lights | What needs you, worst first. Press a light to acknowledge |
| Plan, Brief, Trend, Fleet, Log | Coding queues, today's news, the last three hours, all projects, what last ran and how it ended (from [Flight Recorder](https://github.com/Parzon/flight-recorder)) |
| Overhead | One switch per service. Red guards need two presses |
| Flight computer | Ideas, saved as text files for later, or talked through first |
| The globe | What the model does now: cyan ready, magenta thinking, green answering, amber needs you. The arc is GPU load |

**A source that fails is crossed out.** Aircraft displays do this because an old number that looks fresh is worse than none.

## Run it

Look at it with sample data, no setup:

```bash
git clone https://github.com/Parzon/flight-deck && cd flight-deck
python3 -m http.server 9941 --bind 127.0.0.1 --directory web     # then open http://127.0.0.1:9941/?demo
```

Run it for real (Python 3.12, no other packages):

```bash
cp switchboard.example.toml switchboard.toml       # name your own services and paths
PYTHONPATH=src python3 -m flight_deck check-config --config switchboard.toml
PYTHONPATH=src python3 -m flight_deck serve --config switchboard.toml
```

It listens on 127.0.0.1:9940 only. From another device, forward the port over SSH or use `tailscale serve`.

## How it is built

[docs/architecture.md](docs/architecture.md) shows the system at four zoom levels. [docs/state.md](docs/state.md) is the contract between page and service. [docs/decisions/](docs/decisions/) says why there is no framework, why only listed services can be switched, and why ideas are files.

**Who wrote it.** The backend was written by a language model running on the server it monitors: Muse Glimmer 1.5 30B, on one graphics card. A larger model (Claude) designed the architecture, wrote the contracts, the tests and the page. The small model then implemented sixteen modules, one task at a time, in a sandbox without network. Work was kept only if it passed the visible tests, hidden tests it never saw, and the style and type checks. Fifteen of sixteen passed on the first attempt. Those commits carry a `Task:` and an `Implemented-by:` line.

## Security

- It switches only the systemd user units named in `switchboard.toml`. A request names an id, never a unit or a command.
- Requests that change something must come from the panel's own page. Other sites open in the same browser are refused.
- There is no login: keep it on localhost, behind SSH or a private network.

## Limits

- One machine, one GPU, one user. NVIDIA and llama.cpp only.
- The queue and news pages read the file formats of two sibling tools and stay empty without them.
- Token counts of the local model start when Flight Deck first runs.

## Checks

```bash
./check      # style, types, architecture page and 701 tests; needs uv
```

## Licence

MIT. The [B612](https://github.com/polarsys/b612) typeface is under the SIL Open Font License, see `web/fonts/OFL.txt`.
