# ADR 0004: Tiered Read-Only Cursor Code Reviewer Harness (`orch review --reviewer`)

- **Status:** Amended by ADR 0007 (2026-12-10) — rubric kept, `orch review` retired; partly superseded by 0015 (tiered review)
- **Date:** 2026-12-03
- **Amended by ADR 0018** (2027-01-01): the rubric lives in `rules/review.md`, with no inline fallback.

## Context

ADR 0003 established a read-only Codex CLI reviewer harness (`orch review <task-id>`) as the primary cross-model review gate over Claude Code worker diffs. For routine changes, a single independent reviewer is sufficient and fast. For high-risk, AI/ML, or architecture-heavy diffs, however, a second independent reviewer reduces correlated blind spots further. Cursor CLI (`cursor-agent`) is available locally, but its default configuration enables agent git attribution, disables sandboxing, and leaves write and shell tools unrestricted. We also use CodeRabbit for PR-level review. We need a tiered review policy and a hardened read-only Cursor CLI harness integrated into `orch review`.

## Decision

1. **Tiered 3-Way Read-Only Review Panel:**
   - **Codex (`orch review <task-id>`, default `--reviewer codex`):** Routine primary cross-model reviewer for every task diff.
   - **Cursor CLI (`orch review <task-id> --reviewer both` or `--reviewer cursor`):** Second read-only reviewer run in parallel with Codex on high-risk, AI/ML, or architecture diffs.
   - **CodeRabbit:** Third review layer on GitHub pull requests and diff checks.
2. **Global Read-Only Lock-Down (`~/.cursor/cli-config.json`) + Per-Invocation Enforcement:**
   - Harden `~/.cursor/cli-config.json` globally (preserving unrelated editor/display preferences):
     - `attribution.attributeCommitsToAgent = false`, `attribution.attributePRsToAgent = false`
     - `sandbox.mode = "enabled"`, `sandbox.networkAccess = "user_config_only"`, `sandbox.networkAllowlist = []`
     - `permissions.deny` blocking `Write(**)` and mutating shell commands (`Shell(git push)`, `Shell(git commit)`, `Shell(git checkout)`, `Shell(git reset)`, `Shell(rm)`, `Shell(mv)`, `Shell(cp)`, `Shell(gh pr merge)`, `Shell(gh pr create)`, `Shell(kaggle)`).
   - Enforce read-only mode on every `orch review` Cursor invocation via:
     `cursor-agent -p --mode ask --sandbox enabled --trust --workspace <worktree>`
     with `TMUX` stripped from the environment and optional `--model <model>` passthrough.
   - Load the shared five-axis review rubric from `~/.codex/AGENTS.md` (with an inline fallback if absent) directly into the Cursor review prompt so both reviewers evaluate against identical axes and output format (`APPROVE` / `CHANGES_REQUESTED` / `BLOCKED` and `BLOCKER` / `MAJOR` / `NIT` findings with `path:line`).
3. **Orchestrator Integration (`orch review <task-id> --reviewer {codex,cursor,both}`):**
   - Extend `orch review <task-id>` in `~/Workspace/orchestrator/bin/orch` with `--reviewer {codex,cursor,both}` (default `codex`).
   - Save Codex output to `state/logs/<task-id>-review-codex-<n>.md` and Cursor output to `state/logs/<task-id>-review-cursor-<n>.md`.
   - When `--reviewer both` is selected, execute Codex and Cursor concurrently using `ThreadPoolExecutor(max_workers=2)`, print clearly labeled review sections (`=== CODEX REVIEW ===` and `=== CURSOR REVIEW ===`), and record both log paths in `state/ledger.json`.

## Alternatives Considered

- **Always-on 3-way review for every diff:** Rejected to avoid NIT fatigue, extra latency, and redundant feedback on small or routine changes. Tiering keeps routine reviews fast with Codex while reserving parallel Codex + Cursor review for high-risk, ML, and architectural changes, and CodeRabbit for PRs.
- **Using Cursor CLI as a secondary coding/UI worker:** Rejected to preserve clean single-implementer branch ownership (Claude Code workers in isolated git worktrees) and avoid conflicting edits or unreviewed mutations.
- **Per-invocation `--mode ask` without global `~/.cursor/cli-config.json` lock-down:** Rejected because ad-hoc `cursor-agent` runs outside `orch review` could otherwise mutate files, access the network, or attach agent attribution to commits and PRs.

## Consequences

### Positive
- High-risk, ML, and architectural diffs get parallel, independent review from two CLI harnesses using the exact same five-axis rubric, complemented by CodeRabbit on PRs.
- Defense-in-depth (`~/.cursor/cli-config.json` deny rules + sandbox + `--mode ask`) keeps Cursor strictly read-only and attribution-free both inside and outside `orch review`.
- Routine tasks incur zero extra latency or review noise because `--reviewer` defaults to `codex`.

### Trade-offs
- Running `--reviewer cursor` or `--reviewer both` requires `cursor-agent` to be installed and authenticated locally; missing binaries fail fast with an explicit error.
- Global `Write(**)` and mutating shell deny rules mean `cursor-agent` cannot be used for interactive editing unless the user explicitly overrides or relaxes `~/.cursor/cli-config.json`.
