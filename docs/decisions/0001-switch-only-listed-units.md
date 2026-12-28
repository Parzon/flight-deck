# 0001. The panel switches only units named in a file

Date: 2026-12-29

**Situation.** A web page that starts and stops programs is a remote control for the machine. A bad page in another browser tab could try to use it.

**Choice.** `switchboard.toml` lists the systemd user units that may be switched. A request names an id from that file, never a unit or a command. The service listens on localhost and refuses requests from any other origin. Units that keep the rest alive are marked `guarded` and need a second confirmation to switch off.

**Rejected.** Listing every unit (one wrong click ends the desktop session). Running shell commands from the panel. A password (the owner's SSH or Tailscale login already stands in front, and a password in a browser does not stop a request sent by another page).

**Cost.** A new service has to be added to the file before it appears.
