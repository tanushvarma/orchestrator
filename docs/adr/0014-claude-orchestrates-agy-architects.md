# ADR 0014: Claude orchestrates; agy is architect and researcher; Codex, Cursor and CodeRabbit review

- **Status:** Accepted; partly superseded by 0015 (Cursor second opinion) and 0016 (agy code review)
- **Date:** 2026-12-11
- **Supersedes:** ADR 0009 decision 2 (agy or Claude as interchangeable orchestrator).
- **Amended by ADR 0018** (2027-01-01): the orchestrator role loads through `orch-claude`, and agy, Codex, Cursor and CodeRabbit are optional (decisions 1-3).

## Context
ADR 0009 let agy and Claude take turns as orchestrator, with shared rules in `~/.gemini/config/GEMINI.md`. In practice Claude orchestrated, agy's Gemini quota runs out fast, and every headless agy call loaded the orchestrator rules, telling a one-question architect call to run `orch status` first.

## Decision
1. **Orchestrator:** Claude only (`orch-claude`, devmux window 2). Orchestrator rules live in `~/Workspace/orchestrator/CLAUDE.md` and the runbook in `.claude/skills/orchestrator/` (moved out of `~/.gemini/skills/`).
2. **agy:** PRO is the architect (design options before grilling, independent designs for data-model/interface/architecture decisions, grilling audit and plan critique on every feature build, ranked bug hypotheses after two failed fixes, strategy research). FLASH is the researcher. `~/.gemini/config/GEMINI.md` holds only that role. agy never reviews code (superseded by ADR 0016).
3. **Reviewers:** Codex by default (plan check before Gate 1, every diff before Gate 2), Cursor as second opinion for risky changes, CodeRabbit selectively on correctness-core code, run last.
4. **Source of truth:** `~/.claude/bin/ext-agent` (model tiers, quota pools, job types, guards, usage log) and the `external-agents` skill (routing, fallbacks, guardrails). Other documents point to them.

## Consequences
- No stand-in orchestrator while Claude is rate-limited; wait for the reset.
- PRO and FLASH share one Gemini quota pool, so a quota failure skips the FLASH → PRO research fallback.
- `orch-claude` has no Skill tool, so `CLAUDE.md` imports the external-agents skill directly.
- Every ext-agent call is logged to `~/.claude/ext-agents/usage.log`.
