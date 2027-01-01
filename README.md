# orchestrator

A local-first control hub for running several AI coding agents across multiple repositories from one terminal. A single Claude orchestrator session plans and drives reviews; Claude Code workers do the implementation in isolated git worktrees. agy (Antigravity) is the architect, researcher and first reviewer (PRO), Codex is the second reviewer, CodeRabbit reviews last for correctness-core, and Cursor is a fallback only when Codex is unavailable.

## How work flows

Every change picks a lane, then a track ([ADR 0015](docs/adr/0015-rule-layering-build-policy-and-lanes.md)):

- **Experiment lane:** `exp/*` branches or `experiments/`; no gates or PR until the code is promoted into shared code.
- **Small track** (≤ 3 files, no interface, data-model or architecture change, not correctness-core): plan → OK → build → one review pass (agy PRO → Codex xhigh).
- **Medium track** (more than 3 files, no interface, data-model or architecture change, not correctness-core): draft plan → grilling → Codex plan check → OK → build → one review pass (agy PRO → Codex xhigh).
- **Feature track** (interface, data-model or architecture change, or correctness-core code): one agy PRO design call → grilling + ADR → the resumed agy PRO conversation audits the grilling and critiques the plan while Codex checks the plan against the code → plan approval → build → one review pass (agy PRO → Codex xhigh), plus CodeRabbit last for correctness-core → final diff approval.

When a Small or Medium change also meets a Feature criterion, the stricter track (Feature) wins.

Every change lands through a GitHub PR after approval.

## Tools

| Command | What it does |
| --- | --- |
| `bin/orch` | Multi-repo CLI (`status`, `spawn`, `bg`, `resume`, `diff`, `review`, `merge`, `cleanup`, `hud`): spawns Claude Code workers on isolated git worktrees and branches, runs read-only reviews with Codex (`--reviewer cursor` as a fallback when Codex is unavailable; `--reviewer both` is kept only for compatibility, requires Codex and runs both), tracks tasks in a local ledger, and enforces an absolute token-context budget with handoff to a fresh worker. `orch bg <repo> "<prompt>" [--name T] [--dry-run]` launches a `claude --bg` session in the repo, named `<repo> · <title>` (title from `--name` or a Haiku summary) so it reads clearly in agent view. |
| `bin/orch-hud` | Textual TUI dashboard of live workers, subagents, reviewers and local-model runs. |
| `bin/agentboard` | Live terminal dashboard of token usage and plan limits per agent (Claude Code, Codex, agy, local model). |
| `bin/ask-local` | Runs a prompt, or a full-screen chat, on a local llama.cpp model from `local-models.json`, so agents and scripts can delegate low-stakes text tasks offline. |
| `bin/gemini-app` | Drives several chats in the Gemini Mac app through the Accessibility API (`list`, `new`/`ask`/`fill`/`send`/`read`/`status --chat <name>`, `models`), so jobs run in parallel, one chat each. Needs macOS, `swiftc` (Xcode command line tools) and Accessibility trust for the calling terminal. Chats are recorded by sidebar id in `~/.claude/ext-agents/gemini-app/chats.json`; a flock (`ui.lock`) makes callers take turns on the UI. **Visibility rule:** a job has no visible effect on the Mac. Every command needs the Gemini window minimised or the app hidden; otherwise it prints `VISIBLE: Gemini window is on screen; minimise or hide it` and exits 6 (wait and retry). Any change to the front app (to Gemini), hidden, minimised or window count around a write stops the command (exit 2). It never opens, activates, unhides, unminimises, closes or deletes anything, so keep the window open and minimised. Set the model and thinking level by hand (`set-model`/`set-effort` always stop; `models` reads the current one). Exits: 2 STOP, 4 BUSY, 5 EMPTY, 6 VISIBLE. Measurements: [`tools/gemini-app/TEST.md`](tools/gemini-app/TEST.md). Source: `tools/gemini-app/{core,main}.swift`, compiled to `~/.cache/gemini-app` on first use. |
| `bin/focus` | Stateless tmux pomodoro timer; appends completed focus periods to a daily Markdown note. |

`orch` uses tmux and git directly. The other tools are single-file [uv scripts](https://docs.astral.sh/uv/guides/scripts/) with inline dependencies.

## Requirements

- macOS or Linux, with `git` and `tmux`.
- [`uv`](https://docs.astral.sh/uv/) (runs the scripts and the tests).
- Agent CLIs, only for the features that use them:
  - `claude` (Claude Code): workers spawned by `orch spawn`/`resume`, and usage in `agentboard`.
  - `codex`: `orch review` (read-only reviewer) and usage in `agentboard`.
  - `cursor-agent` (Cursor CLI): optional fallback reviewer for `orch review` when Codex is unavailable.
  - `agy` (Antigravity): architect and first reviewer (PRO) and researcher (FLASH) calls, and its usage in `agentboard`.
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

Decisions are recorded as ADRs in [`docs/adr/`](docs/adr/) (read-only reviewer harnesses, the HUD, context-budget handoff, focus timer, local LLM agent, and more). ADR 0009 is the current workspace decision (tmux + `orch`), ADR 0014 sets the agent roles and ADR 0015 the build policy; ADRs 0007 and 0008 were tried and superseded. Harness ideas wait in [`docs/harness-backlog.md`](docs/harness-backlog.md) for the next 2-weekly batch. Domain terms are in [`GLOSSARY.md`](GLOSSARY.md).

## Tests

```bash
uv run --with pytest --with rich --with textual pytest -q tests
```

### Checks

CI runs two checks on every pull request and every push to `main`. To run both locally:

```bash
uv run --with pytest --with rich --with textual --with pytest-xdist pytest -q -n auto tests
tools/leak-check --base origin/main
```

`tools/leak-check` looks for home paths, keys and AI attribution in tracked files (`git add` new ones first). `--base` also checks every commit since that ref, because a leak that a later commit removes is still public. It prints the place and the rule, never the text it found.

`--terms FILE` also looks for your own private words, such as client or project names, one per line. Keep that list outside the repo; CI does not have it, so run this before you push.
