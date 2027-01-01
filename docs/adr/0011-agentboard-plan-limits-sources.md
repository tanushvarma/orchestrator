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

## Amendment: Gemini web app (2027-01-01)

Gemini jobs now run on gemini.google.com through Claude in Chrome, on a quota pool separate from agy's. Google has no usage API for it, so its usage page is the official source.

- agentboard never opens the page. After a Gemini web job, the Claude session saves the page's text unchanged to `~/.claude/ext-agents/gemini-web-usage.txt`; the file's modification time is the reading time. Without that file the row shows "n/a".
- "Current usage" goes in the 5h column and "Weekly limit" in the weekly one. Reset times on the page are local and have no year.
- The reading is only as new as the last Gemini web job, so the row shows its age. A window shows "—" once its reset has passed, or if its reset time can't be read.
- Cursor is still not scraped.
