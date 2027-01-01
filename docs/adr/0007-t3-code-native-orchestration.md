# ADR 0007: Migrate from tmux + `orch` to T3 Code Native Orchestration

- **Status:** Superseded by ADR 0008 (2026-12-10)
- **Date:** 2026-12-10
- **Supersedes:** ADR 0001, 0002, 0005, 0006. **Amends:** ADR 0003, 0004 (reviewers keep the rubric but no longer run through `orch review`).

## Context

The orchestrator ran as `agy` in a dedicated tmux window, dispatching headless Claude Code workers via `bin/orch`, observed through `orch hud` in a second tmux window, and controlled from a phone through Moshi + Mosh + Tailscale. T3 Code (desktop app, v0.1.15) now hosts the Antigravity, Claude, Codex and Cursor providers, and gives the Antigravity provider a `t3-code` MCP server (`orchestrator_capabilities`, `delegate_task`, `task_status`, `task_cancel`) that starts child agents as visible T3 threads, optionally in their own git worktree.

## Decision

1. **T3 Code is the workspace.** The orchestrator is an Antigravity thread in T3. tmux, `devmux`, `orch hud` and the per-window WezTerm backgrounds are retired.
2. **Delegation via `delegate_task`.** Implementation → Claude child (`isolation: worktree`); local/config/doc edits → `general` child (`isolation: shared`, gated by Code Edit Approval); research → `research` child; reviews → Codex child, plus Cursor for high-risk diffs (`role: review`, `runtimeMode: approval-required`, `isolation: shared`, diffing the worker branch). Merges go through a `general` child after user approval. Templates live in `~/.gemini/skills/orchestrator/SKILL.md`.
3. **Rule-based Context Guard.** Every child task ends with a footer instructing it to stop at ~28% context, commit WIP and emit a HANDOFF block. The orchestrator relays to a fresh child (new worktree, `git merge --ff-only` onto the previous branch), max 3 relays, then pauses.
4. **Shared config.** T3 runs agy with its own config root (`~/.t3/userdata/providers/antigravity/<id>/config`). `GEMINI.md`, `hooks.json`, `plugins/` and `skills/` there are symlinks to `~/.gemini`; `config.json` is a copy of `~/.gemini/config/config.json` (copied, not linked, so T3 can't overwrite the main file).
5. **Notifications and mobile.** T3 Code notifications and T3 remote access replace Moshi pushes, `moshi-hook` job rows and tmux popups. `~/.local/bin/agent-notify` is reduced to a hook shim that returns the expected hook response.
6. **Archive.** `bin/orch`, `bin/orch-hud`, `state/ledger.json` and `state/model_windows.json` moved to `archive/pre-t3/`. The old dashboard daemon is uninstalled. Pre-migration copies of every edited file are in `state/pre-t3-backup-20261210/`.

## Consequences

- Workers are visible as T3 threads instead of headless processes.
- Lost: hard enforcement of the context ceiling (now instruction-based), the task ledger (GitHub Issues + T3 `taskId`s instead), and sandbox-enforced read-only reviewers (now instruction + approval-required pauses).
- The diff-approval hook falls back to "ask" when its TUI isn't running, so agy's own edits go through T3's approval prompt.
- To verify once agy has quota: agy-in-T3 loads GEMINI.md, skills and hooks through the links; and whether T3's Codex children respect `~/.codex/config.toml` (`sandbox_mode = "read-only"`).
- If a T3 update recreates the provider config folder, the links must be redone.

## Addendum (2026-12-10): Claude stand-in orchestrator

While agy's quota is exhausted (resets Dec 12, 7:57 PM MST), a Claude thread on the `~/Workspace/orchestrator` T3 project acts as orchestrator. `CLAUDE.md` there imports `~/.gemini/config/GEMINI.md` (one source of rules) and maps agy-only tools to Claude ones. `.claude/skills/` links the `orchestrator`, `grill-with-docs`, `grilling` and `domain-modeling` skills. If T3 doesn't give Claude the `delegate_task` tool, it falls back to worktree subagents and the read-only Codex/Cursor CLIs.
