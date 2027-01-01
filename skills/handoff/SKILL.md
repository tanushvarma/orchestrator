---
name: handoff
description: Write the session handoff (handoff/LATEST.md + timestamped copy) and copy it to the clipboard.
argument-hint: "What will the next session be used for?"
disable-model-invocation: true
---

# Session handoff

Sessions run this themselves at 300k tokens of context, on a rate limit, after the final push of a finished feature or PR, or when the user says "handoff": Read this file and follow it. The user can also type `/handoff`. Workers never run it. This is separate from orch's worker relay (`~/.local/state/orchestrator/handoffs/`) and the local-model inbox.

Steps 1–3 need no approval: the handoff is a generated status file, not a code edit.

1. Write the snapshot to `handoff/YYYY-MM-DD-HHMM.md` (local time) in the repo root, and overwrite `handoff/LATEST.md` with the same content. Outside a repo, use `~/.claude/handoff/`. A background job can't write into a shared checkout (worktree guard): write it to `~/.claude/handoff/<repo>/` instead.
2. Make sure `handoff/` is git-ignored (`.gitignore` or `.git/info/exclude`). Never commit it.
3. `pbcopy < handoff/LATEST.md` (WSL: `clip.exe`), and tell the user the path.
4. At 300k with work remaining: start one successor from the repo root with `claude --bg --name <slug> --permission-mode <this session's mode> "<resume prompt>"`, tell the user its id, and do no more work here. Approval gates carry over. On a rate limit, or with nothing left to do, start none and give the user the resume prompt.

## Content: about 150 lines or fewer, in this order
1. **Resume prompt:** ready to paste, letting a fresh session pick up exactly where this one stopped. It names the handoff file to read first.
2. **Goal and context:** project goal, deadlines, roles, working rules.
3. **Settled decisions:** one line each, linking to ADRs or docs where they exist.
4. **Current state:** branch, last commit, what was pushed, latest scores and metrics.
5. **In progress, next steps and open questions.**
6. **Gotchas learned:** environment pitfalls, surprising behavior, things that broke.

The file must stand on its own, so a new session never re-asks a settled question. Reference specs, ADRs, issues and commits by path or URL rather than copying them. Redact API keys, passwords and personal details. If the user passed arguments, tailor the handoff to what the next session will focus on.
