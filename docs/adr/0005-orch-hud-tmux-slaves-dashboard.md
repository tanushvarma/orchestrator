# ADR 0005: Unified `orch hud` Dashboard and `3: Slaves` Tmux Workspace

- **Status:** Superseded by ADR 0007 (2026-12-10)
- **Date:** 2026-12-03

## Context

ADR 0002 added per-worker `orch:<task_id>` tmux windows tailing `state/logs/<task_id>.live.log` so Claude Code worker progress could be observed live. In practice, spawning one tmux window per worker fragments visibility across multiple windows, provides no unified view of native AGY subagents (`~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl`), and leaves read-only reviewer outputs (`state/logs/*-review-*.md`) outside the live workspace. Switching between `orch:<task_id>` windows, `orch status`, and log files adds friction during parallel multi-agent runs. We need a single, dedicated observability dashboard that unifies all three agent squads inside one tmux window while keeping the orchestrator session clean and uncluttered.

## Decision

1. **Two-Window Tmux Workspace (`2: Orchestrator` + `3: Slaves`):**
   - **`2: Orchestrator`:** Reserved exclusively for the primary orchestrator session (AGY-only).
   - **`3: Slaves`:** Dedicated to running `orch hud`, a single full-window 3-pane Textual TUI showing all active and recent delegated agents across squads.
2. **Retire Separate `orch:<task_id>` Tmux Windows:**
   - Update `_ensure_worker_tmux_window` in `~/Workspace/orchestrator/bin/orch` to create and touch `state/logs/<task_id>.live.log` (so `orch hud` can tail it immediately) without spawning separate `orch:<task_id>` tmux windows.
   - Make `_close_worker_tmux_window` a clean no-op while preserving call sites in `cmd_merge` and `cmd_cleanup`.
   - Add the `orch hud` subcommand (`cmd_hud`) in `~/Workspace/orchestrator/bin/orch`, verifying `uv` is on `PATH` and executing `uv run --script ~/Workspace/orchestrator/bin/orch-hud` via `os.execvp`.
3. **Standalone Frosted Glacier-Slate Glass 3-Pane TUI (`~/Workspace/orchestrator/bin/orch-hud`):**
   - Self-contained PEP 723 script (`requires-python = ">=3.11"`, `dependencies = ["textual>=0.85"]`) styled for **Frosted Glacier-Slate Glass** with a transparent terminal background (`background: transparent`) so WezTerm's dark frosted glacier glass shines through, glacier blue (`#7dd3fc`) active borders and headers, snow-white (`#f1f5f9`) primary text, muted slate (`#94a3b8`) secondary text, and semantic HP colors (emerald `#34d399`, amber `#fbbf24`, rose `#fb7185`).
   - **Left Sidebar (`Squads`):** Unifies three squads with status dots, task/role subtitles, and context-remaining HP bars:
     1. **AGY Subagents:** Discovers the 15 most recent subagent transcripts under `~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl`, cross-referencing parent transcripts' `invoke_subagent` tool calls (unwrapping double-encoded JSON string arguments) for exact `Role`, `TypeName`, and `Prompt`, and computing context HP from `PLANNER_RESPONSE` token counts.
     2. **Claude Code Workers:** Reads `state/ledger.json` and `state/logs/<task_id>.live.log`, displaying task slug, repo, live status (`running`, `in_review`, `merged`, `error`), and context-remaining HP against the 28% reset threshold.
     3. **Reviewers (Codex / Cursor):** Discovers `state/logs/*-review-*.md`, showing task slug, reviewer, and parsed verdict (`APPROVE`, `CHANGES_REQUESTED`, `BLOCKED`).
   - **Center Pane (`Live Feed`):** Streams formatted output per agent type (live log tail for Claude Code workers, structured `USER/TASK` / `THINKING` / `TOOL CALLS` / `ASSISTANT` / `SEND_MESSAGE` turns for AGY subagents, and full markdown for Codex/Cursor reviews). Auto-refreshes every 1.5s while preserving scroll position when follow-tail is off.
   - **Right Pane (`Task & Files`, collapsible via `e`):** Displays the assigned brief/prompt, model, branch/worktree, token/HP stats, and live `git status --short` + `git diff --stat` for existing worktrees.
   - **Vim-Style Keybindings:** `j`/`k` (`↓`/`↑`) sidebar selection, `J`/`K` (`PgDn`/`PgUp`) feed scroll, `g`/`G` top/bottom, `f` follow-tail toggle, `e` inspector toggle, `/` filter, `r` refresh, `q` quit.

## Alternatives Considered

- **Keep per-worker `orch:<task_id>` tmux windows alongside `orch hud`:** Rejected because duplicate tmux windows clutter the session bar and recreate the window-switching overhead `orch hud` is meant to eliminate.
- **Tmux multi-pane layout running `tail -F` processes:** Rejected because raw `tail` panes cannot parse JSONL AGY subagent transcripts, cross-reference parent `invoke_subagent` roles, compute context HP bars, or switch cleanly across dozens of workers and reviews.
- **Web dashboard / local HTTP server:** Rejected to avoid managing a background daemon and browser tab; a terminal-native Textual TUI fits directly inside tmux (`3: Slaves`) and remains accessible over SSH/Moshi.

## Consequences

### Positive
- Single-pane-of-glass observability across AGY subagents, Claude Code workers, and Codex/Cursor reviewers in `3: Slaves`.
- Zero tmux window proliferation; `2: Orchestrator` stays dedicated to planning and orchestration.
- Zero external virtualenv setup required thanks to PEP 723 inline dependencies executed via `uv run --script`.

### Trade-offs
- Requires `uv` on `PATH` and `textual>=0.85` (cached by `uv` after first launch).
- AGY subagent discovery depends on the local `transcript.jsonl` schema under `~/.gemini/antigravity-cli/brain/`; upstream schema changes will require updating the transcript parser in `bin/orch-hud`.
