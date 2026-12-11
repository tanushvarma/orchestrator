# ADR 0013: Local LLM as an Agent-Agnostic CLI (`ask-local`)

- **Status:** Accepted
- **Date:** 2026-12-10

## Context

We want a free, offline model any orchestrator agent (or the user) can hand self-contained text work to: drafts, reasoning, analysis of piped text. The model is Qwen4-35B-A3B (Cloudroom 2-bit abliterated GGUF) served by llama.cpp `llama-server`. On a 16 GB Mac it only fits with the per-layer embedding table mmapped on SSD (`--lazy-mode on`), and it holds a lot of RAM while loaded.

## Decision

- Expose it as `bin/ask-local` (symlinked to `~/.local/bin`), a plain CLI that Claude, agy, codex, cursor, scripts and the user call identically. Not a tmux pane.
- Each call writes `state/local/runs/<run_id>.jsonl` with a start and an end record. This is the single source of truth: orch-hud shows it as squad "local" in the slaves tab, agentboard as kind "local" in the usage board (free, shown as "local", excluded from the $ total and never marks it partial).
- The server auto-starts on the first call. A detached watcher stops it after 10 minutes idle, never mid-run, to free RAM.
- No web access: it answers from training only (reasoning, drafts, analysis of piped text).
- It is not a route for requests other agents declined. The user has direct use via `! ask-local`.

## Consequences

- Any agent gets local inference with no pane setup; first call after idle pays a ~10-30s load.
- Usage is visible in both dashboards without extra plumbing; `state/local/` is git-ignored.
- Idle shutdown trades latency for RAM on a small machine.

## Alternatives rejected

- **tmux pane running the server:** needs manual start, ties availability to one pane, invisible to non-tmux agents.
- **Load per call:** model load latency on every call is too high.
- **Ollama:** the GGUF needs llama.cpp lazy-mode flags that Ollama does not expose.

## Addendum 2026-12-10

- **Model registry:** `local-models.json` (repo root) maps names to a GGUF path and per-model llama-server flags, plus a default. The registry name is the `--alias` and the `model` field in run records. `LOCAL_LLM_MODEL` overrides the name, `LOCAL_LLM_ARGS` appends extra flags, `LOCAL_LLM_REGISTRY` points tests at another file.
- **Switching:** `ask-local -m <name>` selects a model per call. `state/local/server.model` records the loaded model. If a different model is loaded, the server is swapped only when no other run is in flight; otherwise the call fails with exit 3 ("server busy").
- **Direct use:** `ask-local --chat` is an interactive streaming chat (devmux window 7 "local"). The server starts lazily on the first message, so an open pane costs no RAM. Each turn is logged as its own run with caller `chat`, so it shows in the HUD and usage board.
- **Metal recovery:** llama-server keeps answering `/health` after a Metal compute failure while every completion returns HTTP 500 "Compute error". ask-local restarts the server and retries once; a second failure exits 4.
- **Thinking and output cap:** thinking is off by default per model (registry `thinking`; Qwen3.5-9B produced >5,600 thinking tokens on a 150-word prompt). Every request sends `enable_thinking` explicitly (`--think` or `/think on` turns it on). Output is capped at 1024 tokens by default (registry `max_tokens`, `LOCAL_LLM_MAX_TOKENS` overrides); a capped reply prints a truncation note.
- **Benchmarks (M5 16 GB):** 9B/8B run at ~22.6/24.4 tok/s generation and ~470/520 tok/s prompt with Low Power Mode off, 10.4/10.9 with it on: Low Power Mode halves throughput.

## Evaluation 2026-12-10: local digests vs Haiku

Blind eval: 10 real orchestrator inputs (3 Codex review logs, 3 worker logs/transcripts, 2 git diffs, 2 test/lint outputs; each ≤24k chars), same instruction per kind, scored by an independent blind judge (Opus) on recall, faithfulness, usability (0–5) and whether the orchestrator could safely take the right next step from the digest alone.

| System | Recall | Faithfulness | Usability | Decision-safe | Hallucinations | Median wall |
|---|---|---|---|---|---|---|
| Claude Haiku 5.5 | 5.0 | 4.2 | 4.0 | 10/10 | 9 | 8 s |
| Qwen3.5-9B abliterated Q4_K_M | 4.1 | 2.9 | 3.0 | 6/10 | 20 | 29 s |
| Qwen3-8B abliterated v2 Q4_K_M | 3.3 | 2.5 | 1.7 | 4/10 | 20 | 78 s |

Failure modes of the local models: wrong review verdict (APPROVE for CHANGES_REQUESTED, with invented issues and line numbers), stale state in multi-turn worker logs (reporting committed work as uncommitted), input truncation misread as code defects. Qwen3-8B ignored `enable_thinking: false` (all outputs contained `<think>` blocks), hit the 1024-token cap, and was removed.

Decision: local models do NOT digest anything the orchestrator acts on (worker output, review logs, resume briefs). Use Haiku there. The local 9B stays the default for low-stakes use: direct chat (`ask-local --chat`), drafts a human reviews, private/offline questions. Revisit only with a materially stronger local model, re-running this eval (artifacts were kept outside the repo; rebuild from these criteria).

## Amendment: local chat app and orchestrator coordination

- **Local chat app:** `ask-local --chat` is now a full-screen Textual app (streaming markdown replies, dimmed collapsible thinking, `/model` `/think` `/reset` `/exit`, Ctrl-O model picker, Ctrl-T thinking, Ctrl-C cancels an in-flight reply). It replaces the line REPL and its fzf picker. Why: one interface that shows the real server state (loaded model, thinking, stopped/starting/ready/busy) instead of what the chat last chose. History is in memory only; the sole thing written to disk is each turn's run record (caller `chat`, so the HUD shows it).
- **Switching waits, never kills:** asking for a model other than the loaded one (`-m`, `--start`, the chat) waits until no run from any process is in flight, then swaps. This supersedes the earlier "fail with exit 3 when busy" rule. Why: the server is shared by the orchestrator, agents and the chat; failing made callers retry by hand, and killing would destroy someone else's reply. A run waiting for a switch writes a `waiting` record and does not count as in flight, so two waiters for different models cannot deadlock; the chat shows "waiting for run…".
- **Orchestrator switches reach the chat:** the chat polls the real server state. If the loaded model changes outside the chat, the header follows, history is cleared with a notice, and the next turn uses the loaded model.
- **`ask-local --start [model]`:** loads a model (same wait rule) and exits, to prewarm before a batch of calls.
- **Dependency:** `bin/ask-local` now runs through `uv run --script` (inline `textual` dependency, like `orch-hud`); one-shot behaviour is unchanged.

## Amendment: Local Handoff

- **Handoff, not delegation:** when the orchestrator Claude is stuck (refusal, rate limit, private material) it writes a self-contained brief and pipes it to `ask-local --to-chat`; the brief lands in the user's chat, the local model answers, and Claude reads the answer with `ask-local --last-reply`. The local model still has no tools.
- **The brief previews, never auto-sends:** the chat renders it in the transcript as a "Claude handoff" block with a notice; Enter on an empty input sends it, and typing anything replaces it (the brief is discarded and the text goes as an ordinary message). Why: the user reads exactly what goes to the model and nothing is sent on their behalf. Delivery is a file (`state/local/handoff/inbox.md`, written atomically) that the chat picks up on mount and on each poll; `--to-chat` warns on stderr if no chat is running (detected via `chat.pid`) but still succeeds, so the brief loads on the next start.
- **Only handoff threads are readable:** `--last-reply` prints a reply only while a handoff thread exists. Why: the chat is also the user's private scratchpad, and Claude must never be able to read it.
- **Sending a handoff starts a fresh thread:** history is cleared and a thread id is written. Why: it keeps earlier private turns out of the thread, and the brief is self-contained anyway. The thread ends (thread and `last_reply.md` removed) on `/reset`, an external model switch that clears history, and app exit; ordinary user messages keep it alive.
- **Low trust:** replies come from the 9B model, which the 2026-12-10 eval found unreliable. Claude must verify an answer before acting on it.
