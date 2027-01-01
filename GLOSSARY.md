# Orchestrator Glossary

Domain terms for the multi-repo orchestrator. Current setup: tmux + `orch` (ADR 0009), Claude orchestrating (ADR 0014), a 300k-token budget (ADR 0010) and the build policy (ADR 0015).

## Orchestrator Session
The Claude session on the `orchestrator` project acting as Product Owner / Project Manager. It plans, grills, writes ADRs, and delegates all code writing to Worker Sessions.

## Worker Session
A Claude Code session the orchestrator starts for one piece of work, on its own worktree and branch. It sees only its task brief plus the always-on worker rules.

## Context Guard
The hard stop on a Worker Session once its context reaches the absolute token budget (300k by default), with a warning at 200k. The same numbers apply whatever the model's window.

## Auto-Handoff Relay
Starting a fresh Worker Session after a guard stop, on the same worktree and branch, continuing from a relay handoff note plus the original brief.

## Relay Budget
At most 3 consecutive Auto-Handoff Relays per task before the orchestrator pauses for human review.

## Paused (Context)
The state of a task whose worker hit the Context Guard after the Relay Budget was used up. Its branch and latest handoff note are kept until the user decides how to proceed.

## Read-Only Reviewer
An external agent reviewing an exact diff scope against a shared rubric, without editing anything. agy PRO does the first review and Codex the second; CodeRabbit reviews last for Correctness-core; Cursor is only a fallback when Codex is unavailable.

## Build Policy
The rules for WHAT must happen on any code change: lane and track, gates, reviews, model routing and the harness freeze.
_Avoid_: runbook, process

## Runbook
HOW the orchestrator carries out the Build Policy, step by step. It never restates the policy.

## Experiment Lane
Work on an `exp/*` branch or under `experiments/`, with no grilling or gates, and no PR while it stays there unmerged. Promoting its code into shared pipeline, split, metric, scoring or submission code goes through a track.
_Avoid_: spike, prototype

## Small Track
A change of at most 3 files with no interface, data-model or architecture change and no Correctness-core logic: a short plan, the user's OK, the build, one review pass (agy PRO → Codex xhigh), then final diff approval (Gate 2).

## Medium Track
A change of more than 3 files with no interface, data-model or architecture change and no Correctness-core logic: a draft plan, grilling on it, a Codex plan check, the user's OK, the build, one review pass (agy PRO → Codex xhigh), then final diff approval (Gate 2).

## Feature Track
A change to an interface, the data model or the architecture, or any change touching Correctness-core logic: one agy PRO design call, grilling with an ADR, an agy PRO grilling audit and plan critique (same conversation) alongside a Codex plan-vs-code check, plan approval (Gate 1), the build, one review pass (agy PRO → Codex xhigh), plus CodeRabbit last if Correctness-core, and final diff approval (Gate 2). When a Small or Medium change also meets a Feature criterion, the stricter track (Feature) wins.

## Correctness-core
Code whose bugs silently corrupt results: metrics, keys, data splits, leakage guards, targets and label alignment, output writers, scoring and evaluation, ranking and fallback logic, numeric math.

## Harness Backlog
The list of pending harness ideas (rules, skills, hooks, tooling), applied in one batch at most every 2 weeks. Only a breakage that blocks project work skips the queue.
_Avoid_: todo list

---

# Focus Loop

Personal focus timer shown in devmux's tmux status bar, appended to a daily Markdown note in `$FOCUS_NOTES_DIR` (default `~/Notes`).

## Pomodoro
One timed focus period with a stated Intent (default 50 minutes). It ends either Completed or Abandoned.
_Avoid_: session (clashes with Worker Session), sprint, block

## Intent
The one-line goal stated when a Pomodoro starts.
_Avoid_: task (clashes with orch tasks), goal

## Completed (Pomodoro)
A Pomodoro whose timer reached zero, whether or not its Intent was finished. Earns one 🍅.

## Abandoned (Pomodoro)
A Pomodoro stopped before its timer reached zero. Logged, but earns no 🍅.

## Snooze
The single 5-minute extension offered when a Pomodoro's timer reaches zero.

## Break
The rest period after a Completed Pomodoro: 10 minutes, or a Long Break of 25 minutes after every 4th Completed Pomodoro of the Focus Day.
_Avoid_: pause, rest

## Break Verdict
How a Break was spent: Rested, Cheated (more than 60 seconds total in Work Windows), or Skipped (ended early on purpose). A Cheated Break dims its Pomodoro's 🍅 to ◐.

## Work Window
Any devmux window except `chill` and `usage`.

## Focus Day
The day a Pomodoro belongs to: from 04:00 to 04:00 local time, assigned by when the Pomodoro starts.
_Avoid_: today, date

---

# Local Model

## Local Chat
The user's direct conversation with the local model, separate from agent runs and kept only for the session.
_Avoid_: agent run, worker session

## Local Handoff
Claude passing a stuck problem to the user's Local Chat as a self-contained brief that previews in the transcript (never auto-sent; Enter sends, typing replaces), then reading the local model's answer back.
_Avoid_: delegation, auto-send

## Handoff Thread
The Local Chat conversation started by sending a Local Handoff brief; the only chat content Claude may read, via `ask-local --last-reply`. Ends on `/reset`, an external model switch, or chat exit.
_Avoid_: session, chat history
