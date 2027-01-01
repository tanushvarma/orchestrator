# ADR 0003: Read-Only Codex Code Reviewer Harness (`orch review`)

- **Status:** Amended by ADR 0007 (2026-12-10) — rubric kept, `orch review` retired
- **Date:** 2026-12-03
- **Amended by ADR 0018** (2027-01-01): the rubric lives in `rules/review.md`, and the prompt no longer includes the working tree status.

## Context

Previously, the orchestrator relied on Claude Code workers for implementation in isolated git worktrees and optionally invoked the native Antigravity `research` subagent for cross-model review. Adding OpenAI Codex CLI as a dedicated third model provides independent cross-model review, but running Codex with default permissions risks accidental file mutations, network calls, or unintended shell side effects inside active worktrees.

## Decision

1. **Three-Model Role Separation:**
   - **Gemini (Antigravity):** Product Owner / Project Manager orchestrator (planning, grilling, ADRs, issue tracking, merge gating).
   - **Claude Code (`orch spawn` / `orch resume`):** Autonomous implementer operating in isolated git worktrees.
   - **OpenAI Codex (`orch review`):** Strictly read-only code reviewer inspecting diffs and worktree context without write or network permissions.
2. **Global Read-Only Lock-Down (`~/.codex/config.toml` and `~/.codex/AGENTS.md`):**
   - Configure `~/.codex/config.toml` globally with:
     - `sandbox_mode = "read-only"`
     - `approval_policy = "on-request"`
     - `model_reasoning_effort = "high"`
     - `web_search = "disabled"`
   - Define the global review rubric in `~/.codex/AGENTS.md` covering five axes (spec compliance, correctness and edge cases, AI/ML rigor, architecture and maintainability, and attribution hygiene) with a structured verdict (`APPROVE`, `CHANGES_REQUESTED`, or `BLOCKED`) and severity-grouped findings (`BLOCKER`, `MAJOR`, `NIT`) citing `path:line`.
3. **Orchestrator Integration (`orch review <task-id>`):**
   - Add an `orch review <task-id>` subcommand in `~/Workspace/orchestrator/bin/orch` supporting optional `--model` and `--extra` overrides.
   - Verify the task exists in `state/ledger.json`, its worktree exists, `codex` is available on `PATH`, and `git diff <base>...HEAD` is non-empty.
   - Pipe a concise prompt containing the task brief, issue reference, working tree status, commit log, and review instructions into:
     `codex exec --sandbox read-only -c approval_policy="never" --strict-config --output-last-message <review_log_path> -`
     executed with `cwd=<worktree>` and `TMUX` stripped from the environment.
   - Persist each review to `state/logs/<task-id>-review-<n>.md` (incrementing `n` per review), print the review to stdout, and record `review_count` and `last_review_log` on the task entry in `state/ledger.json`.

## Alternatives Considered

- **Dual worktree worker (allowing Codex to edit and commit fixes directly):** Rejected to keep a clean separation of concerns—one implementer (Claude Code) owns branch state and commits, while the reviewer remains strictly read-only and cannot introduce unreviewed mutations.
- **Per-invocation flags only (no global `~/.codex/config.toml` lock-down):** Rejected because ad-hoc `codex` runs outside `orch review` could accidentally run with write or web-search permissions. Defense-in-depth combines global read-only defaults with explicit `--sandbox read-only -c approval_policy="never" --strict-config` flags in `orch review`.
- **Relying solely on the Antigravity `research` subagent for review:** Rejected as the sole review mechanism because using a third model family (OpenAI Codex) reduces correlated blind spots between the Gemini orchestrator and Claude Code implementer. The `research` subagent remains available as an optional second pass on high-risk diffs.

## Consequences

### Positive
- True three-model separation across orchestration, implementation, and review reduces shared-model blind spots.
- Global read-only sandboxing with web search disabled guarantees Codex cannot mutate worktrees, run destructive commands, or exfiltrate code.
- Review outputs are archived per iteration in `state/logs/<task-id>-review-<n>.md` and linked from the task ledger, making `orch resume` feedback loops traceable.

### Trade-offs
- `orch review` requires the `codex` CLI to be installed and authenticated locally; missing binaries fail fast with an explicit error.
- Because `approval_policy` is overridden to `never` during non-interactive `codex exec`, any command requiring escalation outside the read-only sandbox is immediately denied rather than prompting.
