# ADR 0011: agentboard Plan-Limits Sources (Official Only)

- **Status:** Accepted
- **Date:** 2026-12-10

## Context

agentboard showed token burn per agent but not how much of each subscription plan was left, so rate limits were only discovered when a worker or the orchestrator got throttled. Each provider exposes plan usage differently, and some expose none.

## Decision

agentboard renders a plan-limits panel above the agent table (live and `--once`; hidden with `--no-limits`), using official sources only:

- **Claude** (Claude Code and claude.ai share one plan): `GET https://api.anthropic.com/api/oauth/usage` with the Claude Code OAuth token from the macOS keychain (`Claude Code-credentials`). `utilization` is 0-100 and `resets_at` is ISO-8601. Polled every 60s. The token is held in memory only: never logged, cached or put in errors. An expired token or a 401 shows "stale — open Claude Code to refresh login"; agentboard does not refresh tokens itself.
- **Antigravity:** `agy usage` (TSV, values are *remaining*, flipped to used). Polled every 120s.
- **Codex:** the latest `rate_limits` in the newest `~/.codex/sessions` rollout, mapped by `window_minutes` (300 = 5h, 10080 = weekly, else the "other" column). Read every 30s.
- **Cursor:** shown as "n/a (no official API)". No scraping.

Fetches run in one background thread per provider; the 2s render reads last-known values and dims data older than the provider's poll interval. `--once` fetches synchronously (5s HTTP, 20s subprocess timeouts).

## Consequences

- The panel never blocks the render loop, and a dead source degrades to "n/a" with a reason.
- The Claude endpoint is undocumented and may change; the parser ignores unknown keys and a break shows as "n/a", not a crash.
- Reading the keychain token is a new secret-handling surface, kept to one function with tests that use fake tokens only.
- Cursor stays blank until it ships an official usage API.
