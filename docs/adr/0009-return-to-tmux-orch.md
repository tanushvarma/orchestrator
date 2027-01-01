# ADR 0009: Return to tmux + orch

- **Status:** Accepted; decision 2 superseded by ADR 0014; partly superseded by 0015 (notifications and handoff)
- **Date:** 2026-12-10
- **Supersedes:** ADR 0007 (T3 Code), ADR 0008 (Herder). Re-activates ADR 0005 (orch-hud / slaves dashboard) and ADR 0006 (live context guard).

## Context
The same day, the workspace moved tmux → T3 Code → Herder. The user chose to go back to the tmux setup.

## Decision
1. **Workspace:** tmux via `devmux` (editor / orchestrator / slaves / github windows), with WezTerm per-window backgrounds.
2. **Orchestrator:** agy or Claude Code, interchangeably, in the `orchestrator` window (cwd `~/Workspace/orchestrator`). Shared rules: `~/.gemini/config/GEMINI.md` + `~/.gemini/skills/orchestrator/SKILL.md` (restored from `state/pre-t3-backup-20261210/`). Claude loads them via a thin `CLAUDE.md` that imports GEMINI.md and maps agy-only tools. Switching (rate limits) is manual: handoff → quit → start the other agent → paste resume prompt. State lives in `orch`/ledger/Issues/handoff, so the incoming agent recovers via `orch status` even without a handoff. No automatic failover: the CLIs' rate-limit signals differ.
3. **Workers:** `bin/orch` (spawn/resume/review/merge) and `bin/orch-hud`, moved back from `archive/pre-t3/`, together with `state/ledger.json` and `state/model_windows.json`.
4. **Dotfiles:** chezmoi commit 914c075 reverted: the tmux-guarded diff-approval and agent-notify hooks, the statusLine, the full agent-notify, and the original CLAUDE.md handoff wording.
5. **Herder:** launchd service uninstalled. The app, CLI and `~/.config/herder/daemon.toml` are kept but unused.

## Consequences
- Reviewer read-only is enforced only by instructions again (as before ADR 0007), not by Herder.
- The orchestrator folder keeps its git repo (created for Herder).
- `finish-herder-migration.sh` moves to `archive/herder/`.
