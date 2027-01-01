# ADR 0008: Move Orchestration from T3 Code to Herder

- **Status:** Superseded by ADR 0009 (2026-12-10); context threshold by ADR 0010
- **Date:** 2026-12-10
- **Supersedes:** ADR 0007 (T3 Code native orchestration).

## Context

The tmux setup moved to T3 Code earlier the same day (ADR 0007). The owner then chose Herder (github.com/herder-sh/herder, v0.28.5): a per-machine daemon that hosts agent sessions on their own worktrees and branches, a hub, a macOS app and a phone app. Herder runs Claude Code, Codex, Cursor, Grok and OpenCode; it has no Antigravity or Gemini adapter.

## Decision

1. **Herder is the workspace.** Every agent (orchestrator, workers, reviewers) is a Herder session. T3 Code is retired; its agy config links were removed and its own `config.json` restored.
2. **Orchestrator:** Claude Opus 5.5 in a Herder session on the `orchestrator` project (`CLAUDE.md` imports `~/.gemini/config/GEMINI.md`). agy can take the role experimentally through an OpenCode account whose binary is `agy` (Herder runs `agy acp`); to be tested once agy's quota resets (Dec 12, 7:57 PM MST).
3. **Delegation:** cross-repo workers via the `herder session` CLI (`new --repo`, `wait`, `send`, `status`, `archive`); work in the orchestrator's own repo via Herder's `spawn`/`wait_for` tools. Implementation: `claude-main`, `full-access`. Research: `read-only`. Reviews: `codex-main` (plus `cursor-main` for high-risk diffs) in `read-only` mode, which Herder enforces. Templates: `~/.gemini/skills/orchestrator/SKILL.md`.
4. **Context Guard / Relay:** unchanged from ADR 0007 (instruction footer at ~28%, fresh session fast-forwarded onto the previous branch, max 3 relays).
5. **Accounts:** one login per provider (`claude-main`, `codex-main`, `cursor-main`, plus `agy`), `[failover] pin = true`, no account pooling or CLIProxyAPI (Herder's README warns pooling can get accounts flagged).
6. **Machine limits:** `[resources] max_turns = 3` (orchestrator + 2 workers) and `nice = 10` on the 16 GB Mac; the skill also caps concurrent implementation sessions at 2.
7. **Projects:** the seven managed repos (one added with this change) are declared by GitHub remote and path in `~/.config/herder/daemon.toml`, plus the orchestrator folder as a local-only repo (default mode `full_access`). An old duplicate clone of one repo is excluded.
8. **Edit approval:** the global Claude rule exempts delegated Herder worker sessions (their task text says so); the user's own sessions still ask before each edit.

## Consequences

- Better than T3: reviewer read-only is enforced by Herder, not just instructed; the daemon caps concurrent turns natively.
- Cross-repo workers are top-level sessions (not children), so the orchestrator waits on them with `herder session wait` instead of `wait_for`.
- To verify: the `herder session` CLI works from inside the orchestrator session; agy through the OpenCode adapter (status, model picker, Herder's MCP tools).
