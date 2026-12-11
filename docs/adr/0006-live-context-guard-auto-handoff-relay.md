# ADR 0006: Live Context Guard and Auto-Handoff Relay

- **Status:** Superseded by ADR 0007 (2026-12-10); guard reinstated by ADR 0009, threshold superseded by ADR 0010
- **Date:** 2026-12-03

## Context

Previously, `orch` only evaluated worker context occupancy *after* a worker process exited by reading cumulative token totals from the final `result` event against a single static `context_window_tokens` value (200,000). This created three failure modes:

1. **Mid-run context overrun:** Long-running workers could silently cross the 28% smart-window ceiling mid-turn and degrade well past 50–80% before exiting, because `needs_reset` was only checked after exit.
2. **Inaccurate window accounting across models:** Models with 1M context windows (such as `claude-opus-5-5` or `[1m]` variants) were measured against a hardcoded 200k denominator, while `result.usage` reflected cumulative billed tokens rather than per-turn live prompt occupancy.
3. **Manual relay friction:** When a worker hit the context ceiling, the orchestrator had to manually notice the flag and re-invoke `orch resume`, losing momentum and risking incomplete handoff context for uncommitted edits.

We need a live, model-aware context guard that terminates workers the moment live occupancy reaches the ceiling, captures deterministic worktree state into a handoff artifact, and automatically relays execution to a fresh 0%-context worker within a bounded relay budget.

## Decision

1. **Per-Model Context Window Resolution & Auto-Learning:**
   - Add `model_context_windows` and `default_max_relays` (`3`) to `~/Workspace/orchestrator/repos.json`.
   - Persist auto-learned `contextWindow` observations from `result.modelUsage[m].contextWindow` into `state/model_windows.json` via atomic writes.
   - Resolve the active context window in strict priority order: observed `contextWindow` -> configured/learned table (exact match, then longest prefix match) -> `[1m]` suffix detection (`1,000,000`) -> `context_window_tokens` fallback (`200,000`).
2. **Live Stream Context Guard (`bin/orch`):**
   - Monitor each `stream-json` line emitted by the worker process in `run_claude_worker`.
   - Track the active model from `system/init` and non-synthetic `assistant` messages (ignoring `<synthetic>` entries).
   - Compute live context occupancy per assistant turn from `message.usage` (`input_tokens + cache_creation_input_tokens + cache_read_input_tokens`) divided by the resolved model context window.
   - Persist live `status="running"`, `model`, `context_window_tokens`, `last_context_tokens`, `last_context_pct`, and `relays` to `state/ledger.json` via atomic temp-file + `os.replace` writes so `orch-hud` never reads partial JSON.
   - When live occupancy reaches `max_context_pct` (default `28%`), log a `[guard]` line to `state/logs/<task_id>.live.log`, send `SIGTERM` (escalating to `SIGKILL` after 5s), and mark the stop as intentional (`_stopped_by_ctx_guard=True`, `is_error=False`).
3. **Deterministic Auto-Handoff Relay & Bounded Relay Budget:**
   - On a context-guard stop, generate a deterministic handoff file at `state/handoffs/<task_id>-relay-<N>.md` containing task metadata, guard metrics, original brief (and active review feedback if resuming), `git log -n 8 --oneline`, `git status --short`, committed and uncommitted `git diff --stat`, the last 40 lines of `live.log`, and continuation rules.
   - Inside a shared relay loop (`run_worker_with_context_guard`) used by both `orch spawn` and `orch resume`, if relays used in the current invocation are below `max_relays` (overridable via `--max-relays`), reset live occupancy to 0% and immediately launch a fresh 0%-context worker (`--resume` omitted) with the handoff.
   - If the relay budget is exhausted, write the final handoff, log `[guard] max_relays (<N>) reached — pausing task (status=paused_ctx)`, and set `status="paused_ctx"` and `needs_reset=True` so the operator can inspect and resume cleanly.
4. **HUD & CLI Visibility (`bin/orch`, `bin/orch-hud`):**
   - Display relay counts in `orch status` and `orch-hud` worker subtitles (`<repo> · t<turns> · r<relays>`).
   - Read per-task `context_window_tokens` and `model` in `orch-hud` for accurate HP bars.
   - Surface `paused_ctx` workers in the active-only HUD view with amber (`⏸ ctx`) styling so paused tasks are never hidden.

## Alternatives Considered

- **Post-exit reset only (`needs_reset` on next `orch resume`):** Rejected because a single long turn can still blow past 28% and degrade reasoning quality before exiting.
- **Prompting the worker to self-summarize on `SIGTERM`:** Rejected because a worker already at the context ceiling cannot reliably produce a clean summary before termination; deterministic git + log snapshots captured by `orch` are fast, reliable, and zero-token.
- **Unlimited automatic relays:** Rejected because a stuck or looping worker could burn unbounded tokens and cost; a bounded relay budget (`default_max_relays=3`) with `paused_ctx` provides a clean human checkpoint.

## Consequences

### Positive
- Workers stay strictly inside the 28% smart-window ceiling even during long, multi-tool turns.
- Context HP reporting is accurate for both 200k and 1M context models and stays live in `orch-hud` without partial JSON reads.
- Uncommitted worktree progress survives mid-turn guard stops cleanly through deterministic handoff snapshots and automatic fresh-context relays.

### Trade-offs
- Hard-stopping a worker mid-turn can leave partial uncommitted edits in the worktree, which the relay worker must inspect via `git status` / `git diff` and complete.
- Each relay incurs a small cold-start overhead to re-read relevant files from the fresh 0%-context session.
