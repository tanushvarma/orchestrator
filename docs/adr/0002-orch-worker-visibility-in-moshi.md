# ADR 0002: Live `orch` Worker Visibility and Inbox Integration in Moshi

- **Status:** Superseded by ADR 0007 (2026-12-10)
- **Date:** 2026-12-03

## Context

`orch` dispatches Claude Code workers in isolated git worktrees via `claude -p ... --output-format json`. Because stdout was buffered until process exit, workers ran completely headlessly with no live output in tmux or Moshi, and no Moshi Inbox job tracking. Meanwhile, `~/.local/bin/agent-notify` pushed notifications via a manual `~/.config/moshi/token` webhook POST instead of using the local `moshi-hook` CLI.

## Decision

1. **Streaming Worker Output (`--output-format stream-json --verbose`):**
   - Run `claude` in `run_claude_worker()` with `--output-format stream-json --verbose` via `subprocess.Popen`, reading NDJSON output line-by-line.
   - Persist raw NDJSON lines to `state/logs/{task_id}-turn-{turn}.json` for exact archival and parsing compatibility.
   - Append clean, human-readable assistant text, tool invocations (`[tool] <name>: <target>`), completion summaries, and stderr lines to `state/logs/{task_id}.live.log` (line-buffered).
2. **Dedicated Live tmux Window per Task (`orch:<task_id>`):**
   - Before starting a worker turn, best-effort ensure the `orch` tmux session exists and create a detached window named `<task_id>` running `tail -n +1 -F '<live_log>'` if it does not already exist.
   - Reuse the same window across `orch resume` turns so scrollback is preserved during review.
   - Auto-close `orch:<task_id>` on `orch merge` and `orch cleanup`.
3. **Moshi Inbox Job Rows (`moshi-hook job start/end`):**
   - On turn start, best-effort call `moshi-hook job start --source orch --label <repo> "<task_id> (turn <turn>)"`.
   - On turn end (including interruption via `finally`), best-effort call `moshi-hook job end <job_id> [--error] --message "<status> | ctx <pct>% | turn <turn>"`.
   - Missing `moshi-hook` binaries, offline daemons, or timeouts are swallowed so `orch` never fails due to notification tooling.
4. **Unified Push via `moshi-hook notify` in `agent-notify`:**
   - Update `_send_moshi_push(title, body, source, label)` in `~/.local/bin/agent-notify` to prefer `moshi-hook notify --source <sanitized_source> [--label <label>] --title <title> <body>` (passing `source=harness` and `label=session`).
   - Retain the `~/.config/moshi/token` webhook POST strictly as a fallback when `moshi-hook` is not installed.

## Alternatives Considered

- **Driving workers via `tmux send-keys` directly:** Rejected because shell quoting, exit-code capture, and structured JSON/context-token extraction become brittle compared to `subprocess.Popen`.
- **Moshi Inbox job rows only (no tmux tail window):** Rejected because it provides start/end status without live streaming visibility into what the worker is currently doing.
- **Closing the tmux window after every turn:** Rejected because it discards scrollback while the user is reviewing the worker's output before deciding to `resume` or `merge`.

## Consequences

### Positive
- Every active `orch` worker is visible live from desktop or mobile (Moshi) in its own `orch:<task_id>` tmux window, with full turn-by-turn scrollback until `merge` or `cleanup`.
- Moshi Inbox tracks active and completed worker turns automatically with repo labels, context usage, and error state.
- `agent-notify` uses the same paired `moshi-hook` daemon as `orch` without requiring manual token management, while remaining backward-compatible if `moshi-hook` is absent.

### Trade-offs
- Raw turn logs (`{task_id}-turn-{turn}.json`) are now NDJSON streams rather than a single JSON document; `parse_claude_json` supports both formats.
