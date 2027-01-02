---
name: build-policy
description: What must happen on any code change (lane and track, gates, reviews, model routing, harness freeze). Use before planning or starting any build, fix, refactor or experiment in a repo, and when deciding who reviews a diff.
---

# Build policy

This file says WHAT happens on a build. HOW the orchestrator runs it is in its runbook; HOW to call agy, Codex and CodeRabbit is in the `external-agents` skill. Neither restates this file.

**Who follows it:** the orchestrator and ordinary sessions. Workers started by `orch` don't; they follow their brief. An ordinary session applies the same tracks, gates and reviews on its own branch, without `orch` commands or task ids.

**External tools are optional:** agy, Codex, Cursor, CodeRabbit and the Gemini web app may each be missing. A step that names a missing tool still happens, with the next one in the `external-agents` fallbacks, down to a Claude subagent. Only two parts are skipped instead: agy's first check before a Codex job (§3 says what may stand in for it), and CodeRabbit. At each gate, say which tools did not run (ADR 0018).

## 1. Pick the lane, then the track
State the lane and track in one line before starting. When unsure, ask the user which.

**Experiment lane:** work on an `exp/*` branch or under `experiments/`. No ceremony: no grilling and no gates, and no PR while the work stays unmerged on that branch or in that folder. Anything that reaches the default branch goes through a PR (§2). Promoting experiment code into shared pipeline, split, metric, scoring or output code goes through one of the tracks below.

| Track | When | Steps |
|---|---|---|
| **Small** | ≤ 3 files, no interface, data-model or architecture change, and not correctness-core | 2–3 line plan → the user's OK → build → 1 review pass (§3) → Gate 2 |
| **Medium** | More than 3 files, same exclusions as Small | Draft plan → grill the user on it with `grill-with-docs` → Codex plan check → the user's OK → build → 1 review pass (§3) → Gate 2 |
| **Feature** | Changes an interface, the data model or the architecture, **or** touches correctness-core logic (even 2 lines) | See below |

**Gate 2**, on every track: the user approves the final diff before merge, at the commit that will be merged and after the last fix. A later commit needs a new approval.

When tracks overlap, the stricter track wins: a change that meets any Feature criterion goes to Feature, whatever its size.

**Correctness-core:** metrics, keys, data splits, leakage guards, targets and label alignment, output writers, scoring and evaluation, ranking and fallback logic, numeric math.

### Feature track
1. **One** agy architect call: design options with trade-offs and a pick, plus the full decision tree with a recommendation for each question. Resume that same conversation with `-r <id>` for mid-grill trade-off consults and the end audit.
2. For data-model, interface or architecture decisions, also get an independent Claude design, in parallel, from a fresh subagent that gets only the same brief and never sees agy's answer. If the architect is itself a Claude fallback, use two separate subagents. Show both side by side, disagreements first.
3. Grill the user on the options with `grill-with-docs`, recording the ADR and glossary as decisions settle.
4. In parallel: the agy architect grilling audit and plan critique (same `-r` thread), and a Codex plan-vs-code check. Fold both in.
5. **Gate 1:** the user approves the plan.
6. Opus workers build in an isolated worktree, editing freely.
7. 1 review pass (§3); CodeRabbit last if correctness-core.
8. **Gate 2**, as above.

## 2. Always on (every lane and track)
- **PR-only:** never push or merge to the default branch; every change that reaches it lands through a GitHub PR, merged only after the user approves.
- **Heavy local jobs** (training, big test suites, process pools) run through `heavy-slot -- <cmd>`: 2 slots machine-wide.
- **No secrets or private data to external agents:** secrets, credentials and any private or proprietary data (including competition or client data and personal details) never go to Google, OpenAI, Cursor or CodeRabbit.
- **Permission per repo:** when working on a repo, send nothing to an outside tool, CodeRabbit and web apps included, unless that repo has `"external_agents": true` in `~/.config/orchestrator/repos.json`. A repo that isn't listed, has no setting or is unclear counts as no; if it is listed twice, one no is enough. A refusal is final: try no other outside route, go to the Claude fallback.
- **Opus writes code first** (`default_worker_model` in `repos.json`); never Sonnet for code. Codex and agy write code only (a) when Claude usage is out, or (b) for a specific edit the orchestrator assigns after Opus wrote the code, such as a review fix. Every Codex or agy coding brief names the files, the change and the test command. They work in their own worktree under the same gates; how to start one is in `external-agents`. On repos with competition, private or proprietary data they use synthetic inputs only.

## 3. Reviews
Every reviewer uses the rubric `rules/review.md` in the orchestrator repo and gets an exact scope (`git diff <base>...HEAD` with the branch's own base, named files or a commit); every finding cites file:line.
- **One review pass** on every Small, Medium and Feature diff: agy PRO, then Codex (its newest model, at `xhigh`), blind to each other (ADR 0016). One `ext-agent codex` call runs both; if agy is missing or fails, it warns and Codex runs anyway. When agy's Gemini pool is out, the Gemini web app may do agy's part, for public code only; Codex never waits for it. Without Codex, an installed agy still reviews, and a fallback does Codex's part. Merge both reports, tagging each finding with its reviewer.
- **Extra passes only on request:** more passes or reviewers only when the user asks.
- **CodeRabbit:** correctness-core diffs only, last, after Codex findings are fixed. Skip trivial edits, docs, config wiring and anything it already reviewed.
- State in one line which reviewers ran and why, including why CodeRabbit did or didn't.
- Conflicting findings go to the user with file:line, the reviewer and your recommendation. Report every finding.

## 4. Routing read-only work
Reviews, plan checks, design, research, and any codebase search or log reading too big for a handful of tool calls go to Codex or agy first. Do smaller lookups yourself: each Codex job makes two external calls, and you then read both reports.
- Every Codex job is preceded automatically by agy on the same job and prompt (ADR 0016); routing below picks the Codex job, and agy-first comes with it.
- Codebase Q&A and log reading: Codex `-j qa`.
- Web, paper and doc research: the Gemini web app in Chrome (public information only); agy FLASH `-j research` when it is unavailable or at a limit.
- Design, audits and bug hypotheses: agy architect `-j architect`. Ranked bug hypotheses come after two failed fix attempts.

Use a Claude subagent only when those are missing or fail, when the repo isn't open to outside tools (§2), or for the independent design in the Feature track. Cursor reviews only when Codex is unavailable (commands in `external-agents`); `--reviewer both` is a compatibility option, not a fallback.

## 5. Harness freeze
Harness ideas (rules, skills, hooks, tooling) go to `docs/harness-backlog.md` in the orchestrator repo and are applied in one batch at most every 2 weeks. The only exemption is a breakage, meaning something that blocks project work. Push back on mid-project harness tweaks.
