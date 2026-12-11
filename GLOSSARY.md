# Orchestrator Glossary

Domain terms for the multi-repo orchestrator. Current setup: Herder (ADR 0008).

## Orchestrator Session
The Herder session (Claude, or agy experimentally) on the `orchestrator` project acting as Product Owner / Project Manager. It plans, grills, writes ADRs, and delegates all execution to Worker Sessions.

## Worker Session
A Herder session the orchestrator starts for one piece of work, on its own worktree and branch, identified by its session id: in another repo via `herder session new`, or in the orchestrator's repo via Herder's `spawn` (a child). It sees only its task text and runs on a chosen account (`claude-main`, `codex-main`, `cursor-main`) and permission mode (`read-only`, `ask`, `auto-edit`, `full-access`).

## Context Guard
The instruction-based safety rule appended to every Worker Session task: once the child's context occupancy reaches about 28% of its window, it commits work in progress and ends its turn with a HANDOFF block. (Pre-T3, this was a hard kill enforced by `orch`; see ADR 0006, superseded.)

## Auto-Handoff Relay
Starting a fresh Worker Session after a guard stop: new worktree, fast-forward onto the previous child's branch, and continue from the HANDOFF block plus the original brief.

## Relay Budget
At most 3 consecutive Auto-Handoff Relays per task before the orchestrator pauses for human review.

## Paused (Context)
The state of a task whose child hit the Context Guard after the Relay Budget was used up. Its branch and latest HANDOFF block are kept until the user decides how to proceed.

## Read-Only Reviewer
A Codex (and, for high-risk / AI-ML / architecture diffs, Cursor) Worker Session in Herder's `read-only` mode, reviewing `git diff <default>...<branch>` against the rubric in `~/.codex/AGENTS.md`. Herder refuses every write and command it attempts.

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
