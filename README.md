# orchestrator

A local-first control hub for running several AI coding agents (Claude Code, Gemini/agy, Codex, Cursor) across multiple repositories from one terminal. A single orchestrator session plans and reviews; workers do the implementation in isolated git worktrees.

## Tools

| Command | What it does |
| --- | --- |
| `bin/orch` | Multi-repo CLI (`status`, `spawn`, `bg`, `resume`, `diff`, `review`, `merge`, `cleanup`, `hud`): spawns Claude Code workers on isolated git worktrees and branches, runs read-only reviews with Codex and/or Cursor, tracks tasks in a local ledger, and enforces an absolute token-context budget with handoff to a fresh worker. `orch bg <repo> "<prompt>" [--name T] [--dry-run]` launches a `claude --bg` session in the repo, named `<repo> · <title>` (title from `--name` or a Haiku summary) so it reads clearly in agent view. |
| `bin/orch-hud` | Textual TUI dashboard of live workers, subagents, reviewers and local-model runs. |
| `bin/agentboard` | Live terminal dashboard of token usage and plan limits per agent (Claude Code, Codex, agy, local model). |
| `bin/ask-local` | Runs a prompt, or a full-screen chat, on a local llama.cpp model from `local-models.json`, so agents and scripts can delegate low-stakes text tasks offline. |
| `bin/focus` | Stateless tmux pomodoro timer; appends completed focus periods to a daily Markdown note. |

`orch` uses tmux and git directly. The other tools are single-file [uv scripts](https://docs.astral.sh/uv/guides/scripts/) with inline dependencies.

## Requirements

- macOS or Linux, with `git` and `tmux`.
- [`uv`](https://docs.astral.sh/uv/) (runs the scripts and the tests).
- Agent CLIs, only for the features that use them:
  - `claude` (Claude Code): workers spawned by `orch spawn`/`resume`, and usage in `agentboard`.
  - `codex`: `orch review` (read-only reviewer) and usage in `agentboard`.
  - `cursor-agent` (Cursor CLI): optional second reviewer for `orch review`.
  - `agy` (Antigravity): orchestrator role and its usage in `agentboard`.
  - `gh`: opening and merging PRs from `orch merge` (every change lands via a PR).
- `ask-local` additionally needs `llama-server` (llama.cpp) and local GGUF models.
- `bin/focus` needs `osascript` and `spotify_player`, so it is macOS-only as written. Set `FOCUS_NOTES_DIR` (default `~/Notes`) to the directory for daily notes.

## Setup

```bash
cp repos.example.json repos.json   # list the repos the orchestrator manages
bin/orch --help
```

`repos.json` and `state/` are machine-local and git-ignored.

## Design

Decisions are recorded as ADRs in [`docs/adr/`](docs/adr/) (read-only reviewer harnesses, the HUD, context-budget handoff, focus timer, local LLM agent, and more). ADR 0009 is the current workspace decision (tmux + `orch`); ADRs 0007 and 0008 were tried and superseded. Domain terms are in [`GLOSSARY.md`](GLOSSARY.md).

## Tests

```bash
uv run --with pytest --with rich --with textual pytest -q tests
```
