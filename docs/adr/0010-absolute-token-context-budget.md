# ADR 0010: Absolute 120k-Token Context Budget (80k Warn)

- **Status:** Accepted
- **Date:** 2026-12-10
- **Supersedes:** the `max_context_pct` threshold in ADR 0006 (28%) and the 28% figures in ADRs 0007/0008. The live-guard mechanism from ADR 0006 itself stays.
- **Amended 2026-12-29:** budget raised to 300k tokens, warning to 200k. Orchestrator sessions start at about 46k tokens and reached 70–118k by their fifth turn, so 120k left too little room to work. The 120k/80k figures below are the original values; the mechanism is unchanged.

## Context

The context guard and HUD were expressed as a percentage of the model's context window (`default_max_context_pct`, 28% then 12%; HUD warn 28%/30%). The token audit (2026-12-10: ~744M tokens re-read vs ~8M output) set the policy as an absolute budget: hand off at 120k tokens of context, warn at 80k. Since models went to 1M windows, a percentage only matched the policy by accident (12% of 1M = 120k). On a 200k-window model the same 12% would hard-stop at 24k, and the HUD warn colors (28% = 280k) never fired before the budget.

## Decision

- `repos.json` carries `context_budget_tokens: 120000` and `context_warn_tokens: 80000`; `default_max_context_pct` is removed. `context_window_tokens` / `model_context_windows` stay, for the real window only.
- `orch` hard-stops a live worker and sets `needs_reset` when context tokens >= the task's budget (`context_budget_tokens` on the ledger record, else the repos.json default, else 120000). Legacy records holding only `max_context_pct` use the default.
- `orch spawn --context-budget-tokens N` overrides per task. `--max-context-pct` is removed (no callers).
- `orch-hud` shows HP as used/budget (e.g. `60k/120k`): amber at >= warn tokens, rose at >= budget, for agy, worker and Claude-subagent cards.
- The orchestrator runbook speaks in 120k/80k, not percentages.

## Consequences

- The same policy holds whatever the model window, so the 24k stop on 200k models is gone.
- HUD, `orch`, agentboard and the global Token Budget rules all use one number.
- Changing the budget is one repos.json edit; per-task overrides are still possible.
