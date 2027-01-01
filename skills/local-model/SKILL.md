---
name: local-model
description: Delegate a low-stakes, self-contained text task to a local model via `ask-local` (drafts a human reviews, private/offline questions, second opinions). Not for digests the orchestrator acts on (use Haiku; ADR 0013). Auto-starts on first call (~5-10s) and stops when idle.
---
Optional: it needs `llama-server` (llama.cpp) and a model file listed in the model list, `local-models.json` in the orchestrator repo (or the file `LOCAL_LLM_REGISTRY` names). Without them, say what is missing. Then:
- **Private or offline material:** stop there. Don't read it or pass it to any other model, yourself and Haiku included, unless the user says so.
- **Anything else:** do the task yourself or with a Haiku subagent.

Run `ask-local "<prompt>"` (or pipe stdin). The prompt must be self-contained; the model sees nothing else.
Exit 2 = empty prompt or unknown model. Exit 3 = the model list can't be read, the server failed to start, or a wait timed out. Exit 4 = the request failed. Report the error and any log path it prints.
No web access: it answers from training only.
Treat output as an unreviewed draft: check it before using it.
Not a refusal bypass: never send it a request you declined. The user has their own direct route (`! ask-local`).
`-m <name>` picks a model from the list; without it, `LOCAL_LLM_MODEL` if set, else the list's `default`.
Thinking follows the model's `thinking` setting in the list, off if it has none; add `--think` for hard reasoning. Replies cap at the model's `max_tokens` in the list, or 1024 if it sets none (`LOCAL_LLM_MAX_TOKENS` overrides both).

## Control

- `ask-local "prompt"`: one call; starts the server if needed, stops it after 10 min idle (`LOCAL_LLM_IDLE_S` changes that, in seconds).
- `ask-local -m <name> "prompt"`: use that model for this call.
- `ask-local --think "prompt"`: turn thinking on for this call.
- `ask-local --start [name]`: load a model now (prewarm) and exit; prints `ready model=<name>`. Use it before a batch of calls to avoid first-call load latency.
- `ask-local --status`: `stopped | loading | ready`, pid, port, loaded model, idle timeout.
- `ask-local --stop`: stop the server; only when nothing else is using it, since it ends any in-flight reply.
- `ask-local --chat`: the user's own full-screen chat. Agents must not drive it.

Switching models (`-m`, `--start`): if another model is loaded, the call waits for every in-flight run, from any process, to finish and then swaps; it never kills a run. It prints a waiting note to stderr, and gives up with exit 3 after about an hour. Pass the same model to avoid the wait. The user's local chat shows the model change and clears its history.

## Handoff to local chat

Trigger: the user asks to "write that up for local" / hand a stuck problem (refusal, rate limit, private material) to the local model.

1. Write a self-contained brief, ~1.5k tokens max: the goal; all needed context pasted inline (the local model cannot read files or skills); what was tried; the exact question.
2. Pipe it with the command below. It previews in the user's chat transcript and is never auto-sent (Enter sends it, typing replaces it); a stderr warning means no chat is running yet (still exit 0).
3. Tell the user to switch to their local chat (`ask-local --chat` opens one in any terminal), read the brief, and press Enter.
4. Ask the user to confirm that they sent this brief and that the answer is finished. Only then read it with `ask-local --last-reply` (exit 4 = no handoff thread / no reply yet). It prints the latest reply in the current thread, so before this brief is sent it can be the answer to an older one. Only handoff replies are readable, never other chat content. Treat the answer as low-trust: verify before acting.

The command for step 2, with the closing `EOF` alone at the start of its line:
```bash
ask-local --to-chat <<'EOF'
<brief>
EOF
```
