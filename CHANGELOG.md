# Changelog

What changed for someone using this. Newest first.

## Next
- On a phone the panel is a list: warnings first, the facts in words, switches as rows.
- Works behind the login at /panel/ as well as alone; asks for Face ID when the login wants it.
- A switch that could lock you out says what will happen; "Leave it on" is the first answer.
- Switches that could lock you out say what will happen and ask once more. Set `consequence` in the switchboard.
- The panel can stand under a path of another address, for example `/panel/` behind a login ([front-door](https://github.com/Parzon/front-door)).

## 0.2.0, 2026-12-29
- Talk an idea through with the local model. It writes a brief; you edit it and send it to the idea box. Talks survive a crash, and an answer that was cut off is asked again.
- A log page: what runs, what ended well and what was cut off.

## 0.1.0, 2026-12-29
- The panel: primary display, engine display, four pages, guarded switches, idea box. Desktop and phone.
- The service: live state from the GPU, the model server, coding queues, systemd, the host and Claude Code; two weeks of history; alerts.
