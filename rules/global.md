# Global rules

These rules apply to every Claude Code session on this machine. "The user" is the person at the keyboard. A "worker" is a session that `orch` started to do one task; its prompt says so.

## Edit approval
Before creating or editing any file (unless the user said "auto-apply" or "skip confirmation"):
1. Show the exact diff (`before -> after`) or the new code block.
2. State **Why** and **Purpose** in 1–2 lines.
3. Always invoke `AskUserQuestion` (never plain text) with: **Yes** (apply), **No** (skip), **Edit** (modify first).
4. Wait for the user's answer before writing.

- **Scope:** this gate binds the session talking to the user. Opus workers building an approved plan inside an isolated worktree are exempt: they edit freely, and the gate moves to the final diff (Gate 2 in the `build-policy` skill). Workers never call `AskUserQuestion`; when blocked, they return the question to the orchestrator.
- **Background jobs** (sessions started with `claude --bg`): local commits on the job's own worktree branch are fine, so work survives the end of the session. They don't survive deleting the branch, which `orch cleanup` does. Push, open PRs or merge only after the user approves the final diff.
- **The only files that need no approval** are generated records: the untracked handoff files, and the briefs, answers and usage records of external agents in `~/.claude/ext-agents/`.

## Engineering and AI/ML principles
- **Technical decisions:** optimize for correctness, maintainability and clean architecture; give minimal weight to development time. Push back on shortcuts that add tech debt.
- **Bug fixes:** reproduce the bug first in an end-to-end setting matching real end-user behavior; verify the fix against that exact reproduction.
- **AI/ML rigor:** guard against data leakage, silent shape/dtype bugs and unverified metrics; validate baselines end-to-end on real data before scaling up.
- **Verification:** run the code, tests or CLI to confirm behavior before claiming it works.
- **Git and attribution:** omit AI names, `Co-Authored-By` trailers and agent attribution from all commits, PRs, code and docs.
- **Ambiguity:** ask a crisp clarifying question instead of silently guessing on requirements or design.

## Builds
- **Before any build, fix, refactor or experiment**, load the `build-policy` skill (`~/.claude/skills/build-policy/SKILL.md`): lanes, tracks, gates, reviews, routing, worker model and the harness freeze live there.
- **Workers don't load it.** They follow their brief: build, test, commit and report. They skip tracks, grilling, gates and reviews, which belong to the orchestrator. The other rules here still bind them.
- **PR-only:** never push or merge to the default branch; changes land through a GitHub PR after the user's approval.
- **Heavy local jobs** (training, big test suites, process pools) run via `heavy-slot -- <cmd>`.
- **No secrets or private data to external agents**, ever. What counts is in `build-policy` §2.

## Token budget
- Hand off at **300k tokens** of context (warning at 200k).
- Delegate broad searches and log reading (Codex if installed, else a subagent); read with offset/limit or grep; cap output.
- Batch independent calls; no polling (wait for notifications, or check at ≥10 min).
- Don't re-read files or re-run passing tests.
- One task per session; effort to match (low/medium for mechanical work).

## Handoff
At 300k tokens, a rate limit, a final push, or when the user says "handoff": stop new work, Read `~/.claude/skills/handoff/SKILL.md` and follow it yourself; don't wait for the user to type `/handoff`. Workers are exempt: `orch` hands their work on.
