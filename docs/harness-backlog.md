# Harness backlog

Ideas for changing the harness (rules, skills, hooks, tooling) go here instead of being applied mid-project. The list is applied in one batch at most every 2 weeks (ADR 0015).

Exemption: a breakage, meaning something that blocks project work, is fixed immediately and not queued.

## Backlog

- Codex coding mode: `ext-agent` always runs Codex read-only, and `~/.codex/AGENTS.md` tells every run it is a reviewer.
- `orch spawn` prefixes task ids with the repo even when the slug already has it (`demo-demo-refresh-017`).

## Applied
- 2027-01-01 (exception to the 2-week cadence, the owner's request): Gemini jobs use the web app through Claude in Chrome instead of the Mac app; `orch-claude` starts with Chrome on, and the `bin/gemini-app` driver is deleted.
- 2026-12-31 (exception to the 2-week cadence, the owner's request): no pinned model versions; workers use the `opus` alias, ext-agent resolves the newest agy version, Codex uses its own default.
- 2026-12-29 (exception to the 2-week cadence, the owner's request): context budget 120k → 300k, warning 80k → 200k, orchestrator auto-compact 160k → 400k (ADR 0010 amendment).
- 2026-12-28 (exception to the 2-week cadence): context-guard hook, 160k auto-compact, 16,000-character shell output cap.
- 2026-12-26: Medium-track grilling; AGY_ARCH default to Neon xhigh; ADR 0015 amendments; prompt audit fixes E1-E9.
