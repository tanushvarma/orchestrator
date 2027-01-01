# ADR 0015: Rule layering, build policy, lanes and tracks

- **Status:** Accepted (amended 2026-12-26)
- **Date:** 2026-12-12
- **Supersedes:** the tiered-review decision of ADR 0004 (decision 1), the notification and handoff parts of ADR 0009 (decision 4), and the Cursor second-opinion part of ADR 0014 (decision 3).
- **Amended by ADR 0018** (2027-01-01): the orchestrator role loads through `orch-claude` (decision 1), and external tools are optional, including the agy architect call (decisions 3, 4 and 6, and the review amendment).

## Context
The same rules (tracks, reviewer routing, merge policy, heavy jobs, grilling) were written in several places: the global `CLAUDE.md`, the orchestrator `CLAUDE.md`, the orchestrator runbook, the `external-agents` skill and memory files. They drifted apart. Medium-sized changes had no clear route, a Feature build could call agy PRO twice, and Cursor was both "fallback only" and "second reviewer for risky diffs" depending on the file. Workers never load skills, so rules kept only in skills did not reach them. Moshi phone pushes were no longer used, but `orch` and `agent-notify` still called `moshi-hook`. Frequent mid-project harness tweaks cost more than they saved.

## Decision
1. **Rule layers.** Each rule lives in exactly one layer:
   - global `CLAUDE.md`: always-on one-liners and the triggers that load skills;
   - orchestrator `CLAUDE.md`: rules that apply only to the orchestrator session;
   - skills: procedures;
   - memory: facts written nowhere else.
2. **Three skills, three concerns.** `build-policy` says WHAT must happen on a change (lane, track, gates, reviews, routing, freeze). The orchestrator runbook says HOW the orchestrator carries it out. `external-agents` covers provider mechanics only (how to call agy, Codex and CodeRabbit, fallbacks, guardrails). None restates another.
3. **Lanes and tracks.** Every change states its lane and track before starting:
   - **Experiment lane:** `exp/*` branches or `experiments/`; no grilling, gates or PR. Promoting experiment code into shared pipeline, split, metric, scoring or submission code goes through a track.
   - **Small track:** ≤ 3 files, no interface, data-model or architecture change, and not correctness-core. Short plan, OK, build, Codex pass 1.
   - **Medium track:** more than 3 files, no interface, data-model or architecture change, and not correctness-core. Plan, Codex plan check, OK, build, Codex passes 1 and 2.
   - **Feature track:** interface, data-model or architecture change, or any correctness-core change. One agy PRO design call, grilling with an ADR, then before Gate 1 the resumed agy PRO conversation audits the grilling and critiques the plan while Codex checks the plan against the code; Gate 1 (plan), build, Codex passes 1 and 2, CodeRabbit last if correctness-core, Gate 2 (final diff).
   - When tracks overlap, the stricter track wins: a Small or Medium change that meets any Feature criterion goes to Feature.
4. **One agy PRO call per Feature build.** A single architect call produces the design options and the full decision tree. The same conversation is resumed with `-r <id>` for mid-grill consults and the end audit, instead of starting new calls.
5. **Codex first for read-only work.** Codebase Q&A, log reading, plan checks and reviews go to Codex; research and design go to agy. A Claude subagent is used only when those fail or the repo is closed to external agents.
6. **Cursor is fallback-only.** It reviews only when Codex is unavailable. Pass 2 is Codex with a different model, not Cursor. `orch review --reviewer cursor` is the fallback. `--reviewer both` is kept only as a compatibility option: it requires Codex and runs both reviewers. Cursor log parsing in `orch-hud` stays.
7. **Always-on worker rules travel in the prompt.** Every fresh worker prompt from `orch` (spawn, relay, fresh reset) ends with: PR-only (never push or merge to the default branch), heavy jobs via `heavy-slot`, and no secrets or private data to external agents.
8. **Moshi retired.** `orch` and `agent-notify` no longer call `moshi-hook`; notifications are a native macOS banner outside tmux. No phone push.
9. **Handoff.** The session handoff is a procedure (skill) triggered by a one-line global rule at the 120k-token budget, with a warning at 80k (ADR 0010). Worker relays stay in `orch` on the same worktree, and the local-model handoff (ADR 0013) stays separate.
10. **Harness freeze.** Harness ideas (rules, skills, hooks, tooling) go to `docs/harness-backlog.md` and are applied in one batch at most every 2 weeks. Only a breakage that blocks project work is fixed immediately.

## Alternatives Considered
- **Keep two tracks (Small / Feature):** rejected; large but mechanical changes either got full Feature ceremony or slipped through as Small.
- **Cursor as routine second reviewer:** rejected; a second Codex model gives an independent pass without a second provider's setup, quota and sandbox gaps.
- **Separate agy PRO calls for design, consults and audit:** rejected; each call re-reads the brief and loses the earlier reasoning.
- **Keep Moshi for phone pushes:** rejected; unused, and two independent integrations to maintain.

## Consequences
- A rule change means editing one layer; the others point to it.
- Workers get the PR, heavy-slot and data rules even without the Skill tool.
- The tiered Codex + Cursor panel of ADR 0004 is gone; its read-only Cursor hardening still applies whenever Cursor runs as a fallback.
- Track choice and the 2-week batch cadence are enforced by policy, not code.

## Amendments
- **2026-12-26, grilling:** the Medium track now includes a `grill-with-docs` session on the draft plan, before the Codex plan check. Small stays ungrilled.
- **2026-12-26, reviews:** every track gets one review pass: agy PRO, then Codex, blind to each other. If agy fails, Codex still runs. CodeRabbit still runs last on correctness-core diffs. This replaces "Codex pass 1" and "passes 1 and 2" in decision 3 and "Pass 2" in decision 6.
- **Decision 5, changed by ADR 0016:** agy now runs a blind first-check before every Codex job.
