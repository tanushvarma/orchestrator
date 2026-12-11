# orchestrator

A local-first control hub for running several AI coding agents (Claude Code, Gemini/agy, Codex, Cursor) across multiple repositories from one terminal. A single orchestrator session plans and reviews; workers do the implementation in isolated git worktrees.

## Tools

| Command | What it does |
| --- | --- |
| `bin/orch` | Multi-repo CLI: spawns Claude Code workers on isolated worktrees and branches, runs read-only cross-model reviews, tracks tasks in a ledger, and enforces a token-context budget with automatic handoff. |
| `bin/orch-hud` | Textual TUI dashboard showing live workers, subagents and reviewers as party cards. |
| `bin/agentboard` | Live terminal dashboard of token usage and plan limits per coding agent. |
| `bin/ask-local` | Runs a prompt on a local llama.cpp model (`local-models.json`) so any agent or script can delegate low-stakes text tasks offline. |
| `bin/focus` | Stateless tmux pomodoro timer. |

The Python tools are single-file [uv scripts](https://docs.astral.sh/uv/guides/scripts/) with inline dependencies.

## Setup

```bash
cp repos.example.json repos.json   # list the repos the orchestrator manages
bin/orch --help
```

`repos.json` and `state/` are machine-local and git-ignored.

## Design

Decisions are recorded as ADRs in [`docs/adr/`](docs/adr/) (mobile control over Tailscale and tmux, read-only reviewer harnesses, context-budget handoff, local LLM agent, and more). Domain terms are in [`GLOSSARY.md`](GLOSSARY.md).

## Tests

```bash
uv run --with pytest --with rich --with textual pytest -q tests
```
