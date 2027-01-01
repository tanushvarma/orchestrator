# ADR 0016: agy first-check before every Codex job

- **Status:** Accepted
- **Date:** 2026-12-13
- **Supersedes:** the "agy never reviews code" sentence of ADR 0014 (decision 2).
- **Amended by ADR 0018** (2027-01-01): the Codex prompt now carries the rubric inline and no working tree status (decision 1).

## Context
ADR 0014 kept agy out of code review: Codex reviewed, Cursor was the fallback, CodeRabbit ran last on correctness-core code. Each review therefore came from one model family. The owner wants as much cross-model coverage as possible, and the Gemini quota behind agy has room to spare.

## Decision
1. **agy runs first, blind.** Before every Codex job, both through `ext-agent` and in `orch review`, agy reviews the same change on its own. It never sees Codex output, and Codex never sees agy output; the Codex prompt is unchanged.
2. **Model tier.** agy PRO for review, bughunt and architect jobs; agy FLASH for everything else.
3. **Failures warn and continue.** If agy is missing, out of quota, times out, fails or returns an empty answer, one `WARN agy first-check skipped: <reason>` line goes to stderr and the Codex job runs as before. agy never changes Codex's behaviour or exit codes.
4. **Privacy filter.** agy has no shell, so `ext-agent` appends the commit log and a size-capped diff to its prompt. That diff excludes data, `.env` and credential paths.
5. **`orch review`.** With reviewer `codex` or `both`, agy runs synchronously after the empty-diff check and before Codex, and its answer is saved to `state/logs/<task-id>-review-agy-<n>.md` (same `n` as the Codex log) and recorded in the ledger as `last_agy_review_log` only. It does not count toward `review_count` or `last_review_logs`. Reviewer `cursor` alone (the Codex fallback) runs no agy check.

## Alternatives Considered
- **agy after Codex, seeing its findings:** rejected; it anchors on Codex and loses independence.
- **agy only on Feature-track or correctness-core changes:** rejected; spare quota makes broad coverage cheap, and the trigger rule would be one more thing to get wrong.
- **agy replacing Cursor as the fallback:** rejected; agy cannot run commands or open files beyond the appended diff, so it cannot stand in for a full reviewer.

## Consequences
- About twice the external calls and added latency for every Codex job.
- More findings to triage, some duplicated across the two reviews.
- Gemini quota is spent on review as well as architecture and research; when it runs out, reviews fall back to Codex only.
