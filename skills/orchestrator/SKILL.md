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

## 2. Dispatching workers
- **Implementation, tests, refactors:** an Opus worker in an isolated git worktree:
  ```bash
  orch spawn <repo> <task-slug> \
    --brief "<clear spec, acceptance criteria, files/context, test command>" \
    --issue <N> \
    [--agent <claude-agent-name>]
  ```
  The worker brief always carries the always-on rules (PR-only, `heavy-slot`, no secrets to external agents); `orch spawn` adds them.
- Independent tasks, in one repo or several, can be dispatched in parallel (each gets its own worktree and an `orch/<task-slug>` branch).

## 3. Review and context hygiene (300k budget)
1. When a worker finishes, inspect its output: `orch diff <task-id> --full`.
2. Review pass: the command in external-agents "Review commands" (agy PRO, then Codex), with `-d <worktree> -b <base>`. CodeRabbit when build-policy §3 calls for it. For reviewers that are not installed, follow the fallbacks there.
3. If changes are needed: `orch resume <task-id> --feedback "<specific fixes>"`.
   - `orch resume` checks the worker's last context tokens against the 300k budget: at or over it, it starts a **fresh 0%-context worker** in the same worktree with git history and the feedback.
   - Pass `--force-fresh` any time you want a clean worker session.

## 4. Merge gate (Gate 2)
Never merge without the user's explicit approval. Present:
- Repo, issue number, branch, a 1-paragraph summary of what changed, the test result, which reviewers ran and which did not, and open risks.
- Ask for a **Merge PR / Open PR / Hold** decision. Once approved:
  ```bash
  orch merge <task-id>          # push branch, open PR, merge it, clean up
  orch merge <task-id> --open   # push branch, open PR, leave it unmerged
  ```
- Changes to the orchestrator repo itself follow the same rule: branch, PR, merge on approval.

## 5. Orchestrator context reset
At 300k tokens of context (amber at 200k), a rate limit or a final push: run `orch status`, then Read `~/.claude/skills/handoff/SKILL.md` and follow it.
