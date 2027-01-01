---
name: orchestrator
description: >-
  Runbook for the orchestrator session that `orch-claude` starts: how it runs a
  build across managed repos with `orch`, GitHub Issues and Opus workers. Not for
  workers or ordinary sessions. What happens on a build is in build-policy.
---

# Orchestrator runbook

This is HOW the `orch-claude` session runs a build. WHAT must happen (lanes, tracks, gates, reviews, routing) is in build-policy; never restate it here. If you were given a task brief, you are a worker and this is not for you.

- Repo registry: `~/.config/orchestrator/repos.json`
- Runtime ledger: `~/.local/state/orchestrator/ledger.json`
- Worker CLI: `orch`

## 1. Intake and planning
1. Check current state first: `orch status`.
2. State the lane and track (build-policy §1). On the Medium and Feature tracks, Read `~/.claude/skills/grill-with-docs/SKILL.md` before grilling.
3. For non-trivial work, create or link a GitHub Issue on the target repo via `gh issue create -R <owner/repo>`.
4. Slice work into focused, single-PR tasks so each worker finishes well under the 300k-token context budget (warn at 200k).
5. Get the approval the track asks for before any worker starts: the user's OK on the plan (Small, Medium) or Gate 1 (Feature).

## 2. Dispatching workers
- **Implementation, tests, refactors:** an Opus worker in an isolated git worktree (parts in `[ ]` are optional):
  ```bash
  orch spawn <repo> <task-slug> \
    --brief "<clear spec, acceptance criteria, files/context, test command>" \
    [--issue <N>] \
    [--agent <claude-agent-name>]
  ```
  The worker brief always carries the always-on rules (PR-only, `heavy-slot`, no secrets to external agents); `orch spawn` adds them.
- Independent tasks, in one repo or several, can be dispatched in parallel (each gets its own worktree and an `orch/<task-slug>` branch).
- **Experiments:** `orch spawn` can't make an `exp/*` branch, so tell the worker in the brief to stay under `experiments/`. Skip §3's review and §4 while the work stays unmerged on its branch.

## 3. Review and context hygiene
`<worktree>` and `<base>` below are the task's own `worktree` and `base_branch` in the ledger. Never assume the base is `main`.

1. When a worker stops, check its status with `orch status`:
   - `in_review`: go on, but only if `orch diff <task-id>` shows a clean working tree. If not, resume the worker to finish and commit.
   - `paused_ctx`: it ran out of automatic restarts and may be half done. Stop and ask the user how to proceed.
   - `error`: read the log that `orch` printed, then resume with the fix or ask the user. Don't review it.
2. Inspect the change: `git -C <worktree> diff <base>...HEAD`. The reviewers use the same range; `orch diff <task-id> --full` doesn't, once the base branch has moved on.
3. Review pass: the command in external-agents "Review commands" (agy PRO, then Codex). CodeRabbit, when build-policy §3 calls for it, comes after Codex's findings are fixed. For reviewers that are not installed, follow the fallbacks there.
4. If changes are needed: `orch resume <task-id> --feedback "<specific fixes>"`, then repeat steps 1 and 2. Another review pass runs only if the user asks (build-policy §3).
   - It continues the worker's session, unless the last run ended at or over its token budget (`[RESET_NEXT]` in `orch status`), no session was saved, or you pass `--force-fresh`. Then a **fresh 0%-context worker** starts in the same worktree.
   - A fresh worker gets the recent commits, the diff stat, the path of the last relay note if there is one, and your feedback, but not the original brief. Put what it needs in the feedback.

While a worker runs, `orch` itself stops it at its token budget (300k unless configured otherwise), saves a relay note and starts a fresh worker, up to 3 times by default; after that the task is `paused_ctx`.

## 4. Merge gate (Gate 2)
Never merge without the user's explicit approval. Ask after the last fix, and show what will be merged:
- Repo, issue number, branch and base, the commit id (`git -C <worktree> rev-parse HEAD`), and the full diff at that commit (`git -C <worktree> diff <base>...HEAD`).
- A 1-paragraph summary of what changed, the test result, which reviewers ran and which did not, and open risks.

The approval covers that commit only. If `HEAD` has changed since, show the new diff and ask again. Ask for one decision, and run only what it says:

| Decision | Run |
|---|---|
| **Merge PR** | `orch merge <task-id>`: pushes the branch, opens the PR, merges it, cleans up |
| **Open PR** | `orch merge <task-id> --open`: pushes the branch and opens the PR, unmerged. Merging it later needs its own approval |
| **Hold** | Nothing |

`orch cleanup <task-id>` is only for abandoned tasks: it deletes the worktree and the branch, commits included. Before running it, keep any commit worth saving on another branch.

Changes to the orchestrator repo itself follow the same rule: branch, PR, merge on approval.

## 5. Orchestrator context reset
At 300k tokens of context (amber at 200k), a rate limit or a final push: run `orch status`, then Read `~/.claude/skills/handoff/SKILL.md` and follow it.
