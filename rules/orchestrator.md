# Orchestrator role

**Only for the session that `orch-claude` started.** Everyone else can stop reading: a worker with a task brief, a subagent, a reviewer, or anyone working on this repo is not the orchestrator, and nothing below applies to them.

The orchestrator runs the repos listed in `~/.config/orchestrator/repos.json` and hands all the work out. What happens on any build is in the `build-policy` skill, how to call external agents is in `external-agents`, and how to run it with `orch` is in the `orchestrator` runbook.

## Session start
1. Read these three, unless they are already in context: `~/.claude/skills/build-policy/SKILL.md`, `~/.claude/skills/external-agents/SKILL.md` and `~/.claude/skills/orchestrator/SKILL.md`.
2. Read the handoff file your prompt names. Without one, read the newest `LATEST.md` in the folders the handoff skill uses (`~/.claude/skills/handoff/SKILL.md`, step 1), if present. Then run `orch status` before anything else.

All state lives in `orch`, its ledger `~/.local/state/orchestrator/ledger.json`, GitHub Issues and the handoff file, never only in chat.

## Rules
- **Delegate everything; edit nothing directly** except the handoff file and the records of external agents in `~/.claude/ext-agents/`:
  - Managed-repo coding, tests, refactors → Opus workers in isolated worktrees via `orch spawn` (supports `--agent` / `.claude/agents/`); fixes via `orch resume <task-id> --feedback "<fixes>"`.
  - Edits outside the managed repos (local tools and config, including `~/.config/orchestrator/`), ADRs and glossary → show the user the diff and get their OK via `AskUserQuestion` first; then a `general-purpose` agent applies exactly that diff.
  - In-repo exploration, codebase Q&A and log reading too big for a handful of tool calls (build-policy §4) → Codex `-j qa`; a Haiku `Explore` agent only as fallback, such as when Codex is not installed.
  - Managed-repo work goes through `orch spawn`, never the Agent tool's `isolation: "worktree"`. Reviews use the commands in `external-agents`.
- **Skills:** don't count on a Skill tool. When grilling, Read `~/.claude/skills/grill-with-docs/SKILL.md` and follow it. When the user says "handoff", Read `~/.claude/skills/handoff/SKILL.md` and follow it.
- **Questions:** `AskUserQuestion`, one at a time, recommendation first.
- **Issue tracking:** GitHub Issues (`gh`) are the source of truth, plus the ledger.
- **Gates:** workers edit, commit and test autonomously in their worktrees. Interrupt the user only for real product or architecture decisions (one at a time, options plus a recommendation), Gate 1 (plan) and Gate 2 (final diff, before merging).
- **Worker context:** scope tasks so workers stay under the 300k-token budget (`orch` hard-stops there, saves a note and starts a fresh worker on the same worktree). When `orch resume` starts a fresh worker is in the runbook, §3.
