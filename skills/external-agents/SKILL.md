---
name: external-agents
description: How to call the read-only external agents (agy architect, agy FLASH researcher, Codex reviewer and codebase Q&A, CodeRabbit), with briefs, fallbacks and guardrails. Use whenever a design, research, plan check, code review, codebase question or bug-hypothesis job goes out; build-policy says when.
---

# External agents: architect, researcher, reviewers, backup coders
When each agent runs is in `build-policy`; this file is how to call them. By default they are read-only and fixes go back to the worker via `orch resume <task-id> --feedback "<fixes>"` (an ordinary session makes them itself). A coding task under build-policy §2 is the only exception, and its brief names the files they may change. There is no tool for that yet: `ext-agent` is read-only. The user starts Codex or agy by hand in a new worktree; otherwise the work waits for Claude.

**Before every call**, check that the repo is open to outside tools (build-policy §2). Do this yourself, right before each one: CodeRabbit and web apps don't check, and `orch review` still lets a repo without a setting through.

Every one of them is optional. If a tool is not installed, go straight to the next entry under Fallbacks.

## Run
`ext-agent <agy|codex|cursor> -j <job> -n <slug> [-d <repo>] [-b <base>] [-m model] [-e effort] [-r <id>] "<prompt>" | -f <brief file>`, with Bash `run_in_background: true`; keep working and read the printed `.md` when notified.
- Jobs: `architect | research | review | qa | bughunt | other`. For agy the job picks the model: architect → `AGY_ARCH`, review and bughunt → PRO, anything else → FLASH. `AGY_ARCH` / `AGY_PRO` / `AGY_FLASH` at the top of ext-agent are the source of truth; `-m` overrides. Models always follow the newest release: the agy settings name a family and effort (`neon-xhigh`) and ext-agent picks its newest version, Codex uses its own default, Claude uses the `opus` alias. Never pin a version. If ext-agent warns about a new Gemini family, ask the user whether to use it.
- **agy-first (ADR 0016):** every `codex` call first runs agy on the same job and prompt, blind and time-limited; a failure, or no agy at all, prints `WARN agy-first skipped` on stderr and Codex runs. agy review/bughunt prompts get the branch log and a filtered diff (data/, .env, credential and secret paths excluded, 200 KB cap); `-b <base>` sets the base.
- Every call saves `<stamp>-<prov>-<slug>.brief.md` (exactly what was sent) beside the answer in `~/.claude/ext-agents/` and appends a line to `usage.log`. `<stamp>` is the date and time of the call. Write the file for `-f` in that folder too. `-r <id>` resumes a conversation (agy, cursor): use it instead of re-sending a brief.

## Roles
| Who | Use for |
|---|---|
| agy architect `-j architect` | Design options and decision trees, independent designs, grilling audits and plan critiques, ranked bug hypotheses, problem and strategy research (public information only) |
| agy first-check | Runs automatically before every Codex job: review and bughunt on PRO, qa on FLASH. Findings merged with Codex's. |
| agy FLASH `-j research` | Papers, docs, library comparisons, "how do others do X", version and license facts, summaries of long documents. Send whole documents, not excerpts. |
| Codex | Plan-vs-code checks, diff reviews (`-j review`), codebase Q&A and log reading (`-j qa`), bug hunting, architect and research fallback. Weekly use: `agentboard` |
| CodeRabbit | Correctness-core diffs, run last |
| Cursor | Last-resort fallback only, while its free tier answers |

## Briefs
Every new architect conversation starts with `-f`, a brief filled from `~/.claude/skills/external-agents/agy-brief.md`; ext-agent refuses an architect brief missing any of its six sections. The Codex architect fallback takes the same brief. A follow-up with `-r <id>` sends only the new question.

## Review commands
Every review uses the one rubric, `rules/review.md` in the orchestrator repo. If it is missing or empty, stop: nobody reviews without it (ADR 0018). To find it (set it in the same Bash call that uses it):
```bash
rubric="$(dirname "$(realpath "$(command -v orch)")")/../rules/review.md"
```
`<base>` is the branch's own base: `base_branch` in the ledger for an `orch` task, otherwise the branch it will merge into. Every reviewer looks at `git diff <base>...HEAD`.

- Review brief, a file for `-f`: the rubric's full text, then the exact scope and what the change has to do.
- Review pass (agy PRO, then Codex): `ext-agent codex -j review -n <slug> -d <repo-or-worktree> -b <base> -e xhigh -f <review brief>`. `orch review` has no effort flag, so don't use it for this pass.
- agy alone, when Codex is missing: `ext-agent agy -j review -n <slug> -d <repo-or-worktree> -b <base> -f <review brief>`.
- Cursor: `orch review <task-id> --reviewer cursor`, which adds the rubric itself. Without an `orch` task: `ext-agent cursor -j review -n <slug> -d <repo-or-worktree> -b <base> -f <review brief>`.
- CodeRabbit, in the worktree under review: `coderabbit review --agent --committed --base <base> -c "$rubric"`. Its free allowance is ~3 reviews, then a 5–40 min wait. Never pass `--use-credits`. Not installed: skip it and say so.

## Fallbacks
Say in one line whenever an answer came from a fallback.
- **Architect:** agy architect → Gemini web app, only if agy is out of quota (exit 3) and the brief is public → Codex (`-j architect`, same brief) → Claude Opus subagent. Codex and Claude can't be resumed with `-r`: for a follow-up, paste the earlier answer into the next brief.
- **Research:** Gemini web app → agy FLASH → agy PRO, only if FLASH failed (exit 4) → Codex (`-j research`) → Claude Haiku subagent. For PRO, pass `-m` with the value of `AGY_PRO`. FLASH and PRO share one Gemini quota pool, so after a quota exit (3) skip PRO.
- **Gemini web app:** driven in Chrome with the Claude in Chrome tools; Read `~/.claude/skills/external-agents/gemini-web.md` first. Research goes here first. For architect, review and bughunt jobs it may do agy's part when agy's Gemini pool is out (exit 3), for public code only. Codex never waits for it. Never control the Gemini Mac app.
- **Codebase Q&A:** Codex (`-j qa`) → Claude Haiku subagent.
- **Plan check and bug hunting (`-j bughunt`):** Codex → Claude subagent.
- **Review:** Codex missing or failed → Cursor (if its free tier answers) → Claude Opus review subagent with the same review brief, flagged as a fallback from the same model family as the worker. This replaces Codex's part only: an installed agy still reviews, by itself if Codex is missing.
- Claude fallbacks: Agent tool with `run_in_background: true`, prompt prefixed with the read-only rules (cite a URL or file:line for every claim; end with a 'Confidence / gaps' line).

Exit codes: 0 answered · 2 usage error (fix the call) or refused (final: no other outside tool, go to the Claude fallback) · 3 `QUOTA_EXHAUSTED` (the wrapper remembers the reset per quota pool and fails fast; fall back now) · 4 `FAILED` (read the `.err`, fix the prompt, retry once, then fall back).

## Guardrails
- Read-only unless the brief is a coding task under build-policy §2. Opus writes code first.
- Private data stays home: competition or client data, secrets, credentials and personal details never go to Google, OpenAI, Cursor or CodeRabbit (build-policy §2). ext-agent refuses repos marked `"external_agents": false`; for a repo without a setting, you refuse. Ask the user whenever unsure whether something counts.
- Sanitized clone: `-d` on a git repo runs the agent in a detached worktree of HEAD, so ignored files (data/, .env) are absent and uncommitted changes are invisible; commit first or paste the diff. This stops accidental reads only: an agent could still open an absolute path elsewhere.
- Headless agy has no shell. ext-agent allows file reads only inside the sanitized worktree, for that call only. A non-empty `denied` or an empty answer means it tried a blocked tool: re-ask, steering it to web search.
- At most 2 external tasks at once, all tools combined (Mac cap); Gemini web jobs don't count toward it. agy-first runs inside the Codex call, one after the other, so it takes no extra slot, but each Codex job takes about twice as long and makes two external calls.
- Output is unverified: check the cited URLs or file:lines before they drive a decision, and tell the user which tool said what.

## Usage report
Calls in the last 7 days, today included, by provider, model and job:
`awk -F'\t' -v s=$(date -v-6d +%F) '$1>=s{c[$2" "$3" "$4]++}END{for(k in c)print c[k],k}' ~/.claude/ext-agents/usage.log | sort -rn`
