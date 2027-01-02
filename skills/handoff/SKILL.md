---
name: handoff
description: Write the session handoff (LATEST.md + timestamped copy), copy it to the clipboard and start the next session if work remains.
argument-hint: "What will the next session be used for?"
disable-model-invocation: true
---

# Session handoff

Sessions run this themselves at 300k tokens of context, on a rate limit, after the final push of a finished feature or PR, or when the user says "handoff": Read this file and follow it. The user can also type `/handoff`. Workers never run it. This is separate from orch's worker relay (`~/.local/state/orchestrator/handoffs/`) and the local-model inbox.

Steps 1–3 need no approval, because they only write generated files that git doesn't track. Any other file change needs the normal approval.

1. **Pick one folder and use its absolute path in every step below** (`<dir>`):
   - `<repo root>/handoff`, if git ignores it and tracks nothing in it: in the repo root, `git check-ignore -q handoff/LATEST.md` succeeds and `git ls-files handoff` prints nothing.
   - Otherwise `~/.claude/handoff/<repo>`, where `<repo>` is the name of the repo's folder. Use this in a background session (started with `claude --bg`) too, because Claude Code stops those from writing into a shared checkout.
   - Outside a repo, `~/.claude/handoff`.

   Never commit a handoff or overwrite a tracked one. Adding `/handoff/` to `.gitignore` or `.git/info/exclude` needs the normal approval; until then, use the home folder.
2. Write the snapshot to `<dir>/YYYY-MM-DD-HHMM.md` (local time), and overwrite `<dir>/LATEST.md` with the same content.
3. Run `pbcopy < <dir>/LATEST.md` (WSL: `clip.exe`), and tell the user the absolute path.
4. At 300k with work remaining, start one successor, tell the user its id, and do no more work here. On a rate limit, or with nothing left to do, start none and give the user the resume prompt.
   - **Orchestrator session** (started by `orch-claude`): its successor starts only through `orch-claude`, never plain `claude`, which would lose the role. If you can't start one that way, give the user the resume prompt to paste into a new `orch-claude` session.
   - **Any other session:** from the repo root, or the current folder outside a repo, run `claude --bg --name <slug> "<resume prompt>"`. Add `--permission-mode <mode>` only if you know this session's mode; never guess it.

## Content: about 150 lines or fewer, in this order
1. **Resume prompt:** ready to paste, letting a fresh session pick up exactly where this one stopped. It names the handoff file to read first, by absolute path. It never tells the reader to act as the orchestrator; only `orch-claude` gives that role.
2. **Goal and context:** project goal, deadlines, working rules, and who does what.
3. **Settled decisions:** one line each, linking to ADRs or docs where they exist.
4. **Gates:** one line for each approval the work needs (plan, edits, final diff, PR, merge). Mark it **pending** or **approved**; if approved, say what exactly was approved and at which commit. Anything unclear is pending. A settled decision is not an approval.
5. **Current state:** branch, last commit, what was pushed, latest scores and metrics.
6. **In progress, next steps and open questions.**
7. **Gotchas learned:** environment pitfalls, surprising behavior, things that broke.

The file must stand on its own, so a new session never re-asks a settled question; it does ask for every pending gate. Reference specs, ADRs, issues and commits by path or URL rather than copying them. Redact API keys, passwords and personal details. If the user passed arguments, tailor the handoff to what the next session will focus on.
