# 0003. Ideas are Markdown files that Claude Code reads

Date: 2026-12-29

**Situation.** Ideas typed into the panel should be picked up later by Claude Code, which runs on the owner's subscription, not through a paid API.

**Choice.** One Markdown file per idea in the projects folder, with a small header (`status: open`, `taken`, `done`, `rejected`). The rules file in that folder tells Claude to look there. No program calls a model.

**Rejected.** A database table (Claude would need a tool to read it). GitHub issues (emails). Calling a model on every idea (cost, and text from a web form would drive an agent without anyone looking).

**Cost.** Nothing happens to an idea until a Claude session starts.
