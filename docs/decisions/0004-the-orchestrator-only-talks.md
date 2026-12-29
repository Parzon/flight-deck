# 4. The orchestrator only talks

**Situation.** The owner wants to talk ideas through with the local model, and later hand them to Claude Code. The panel can be reached from other devices, and a local model can be led astray by what it reads.

**Choice.** The model gets a prompt and returns text. The program around it gives it read-only files and no network. Nothing it writes is run, saved as an idea or sent anywhere until the owner presses the button.

**Price.** It cannot start a queue or flip a switch when asked to. The owner does that with the switches.

**Instead of.** An agent with tools for the switches and the queue. That needs a list of allowed actions, each with a confirmation, and can be added later on top of this.
