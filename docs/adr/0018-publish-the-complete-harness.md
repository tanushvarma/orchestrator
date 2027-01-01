# ADR 0018: Publish the complete harness from one repo

- **Status:** Accepted
- **Date:** 2027-01-01
- **Amends:** ADR 0003 (decisions 2 and 3) and ADR 0004 (decision 2) on the rubric location and review prompt; ADR 0014 (decisions 1-3); ADR 0015 (decisions 1, 3, 4 and 6, and its review amendment); ADR 0016 (decision 1).

## Context
The harness was only partly in this repo: the workflow rules, the review rubric and several tools lived in the owner's home directory, so a clone did not give a working setup. Review also leaked. `orch review` ignored `external_agents: false`: `ext-agent` refused the repo, `orch` logged that as "agy skipped" and ran Codex anyway. Codex and Cursor prompts also listed untracked file names.

## Decision
The review changes (the "no" in 3, and 8) ship with this ADR. The rest lands in later PRs.

1. **One repo, one source of truth.** This repo is the complete harness, and the owner runs it from the same checkout everyone else clones. `orch setup` links it into place. There is no plugin in v1: plugins can't load always-on rules or put commands in the normal terminal.
2. **Rules are public, personal data is not.** Workflow rules are published. Personal preferences, repo lists and state stay outside the repo, in `~/.config/orchestrator` and `~/.local/state/orchestrator`.
3. **External AI tools need an explicit yes or no per repo; unknown means no.** `orch review` now refuses when any entry in the repo list is invalid, the alias is unknown, the answer is no, or the worktree is not one of the registered repo's own. It checks first thing and again right before each reviewer starts, so permission withdrawn mid-review stops the rest. Nothing overrides a refusal. A missing `external_agents` key counted as yes when this ADR was accepted; since the amendment on `ext-agent` and `heavy-slot` below it is a no.
4. **Worker permission mode has no default.** It is chosen at setup.
5. **Review fallback.** Without Codex, review falls back to Cursor, then to a read-only Claude reviewer labelled as the same model family as the worker.
6. **The orchestrator role loads through the `orch-claude` launcher,** not the repo's `CLAUDE.md`, so opening the repo does not turn a session into the orchestrator. This changes the "orchestrator `CLAUDE.md`" layer of ADR 0015 decision 1 and the location in ADR 0014 decision 1.
7. **Optional tools may be missing.** agy, Codex, Cursor and CodeRabbit are optional, and the gate says which ones did not run. ADR 0014 (decisions 2 and 3) and ADR 0015 (decision 3) made agy and Codex fixed steps, ADR 0015 decision 4 did the same for the agy architect call, and its review amendment for CodeRabbit on correctness-core diffs. `--reviewer both` required Codex (ADR 0015 decision 6).
8. **One rubric, private prompts.** Every reviewer gets the rubric from `rules/review.md` inline, and no prompt contains the working tree status. This changes the Codex prompt that ADR 0016 decision 1 kept unchanged; agy and Codex stay blind to each other.
9. **Freeze exemption.** The owner approved a one-time exemption from the two-week harness batch (ADR 0015 decision 10) on 2027-01-01, for this project only.

## Alternatives Considered
- **Plugin plus checkout:** rejected; two install paths to keep in step, and the checkout is needed anyway.
- **Pinned release folders:** rejected; the owner would run something other than what is being edited and published.
- **A private overlay repo:** rejected; rules would again live in two places and drift.

## Consequences
- A broken or missing repo list now blocks review instead of letting it through.
- The published rubric is the only copy; if it is missing, review stops.
- **Known limit:** Codex CLI may still load its own global `AGENTS.md`. `orch` no longer reads or points to that file, but does not stop Codex from doing so.
- **Known limit:** the prompt no longer lists untracked files, but a reviewer with read access to the worktree can still open them.

## Amendment 2027-01-01: where config and state live
This fills in decision 2. All tools ask one module, `lib/orch_paths.py`, so two tools can never use different ledgers. Nothing is moved yet.

| | New place | Old place (in the repo's main checkout) | Variable | File that decides |
| --- | --- | --- | --- | --- |
| Config | `~/.config/orchestrator/` | `repos.json` | `ORCH_CONFIG_DIR` | `repos.json` |
| State | `~/.local/state/orchestrator/` | `state/` | `ORCH_STATE_DIR` | `ledger.json` |

Config and state are chosen separately, by the first rule that fits:

1. **The variable is set and not empty:** use that folder and compare nothing. `~` is expanded; a relative path is an error.
2. **The file is in one place:** use that place.
3. **The file is in both places:** if one is a symlink to the other, use the new place. Hard links count as two files. If not, refuse and name both, even when the contents match, because the first write would make them differ.
4. **The file is in neither place:** state uses the new folder if it exists, else the old one if it exists, else the new one. Config uses the new folder.

Also:

- **State is one real folder.** If `ledger.json` is a symlink, the folder of the real ledger is used for everything: the lock, logs, handoffs and `local/`. The real file must also be called `ledger.json`.
- **A ledger that vanishes is not started again.** If a run has seen the ledger and it is then gone or replaced by a link, `orch` refuses to write. It still prints what the worker or reviewer did.
- **The repo list is looked up again before each reviewer starts.** A different or unclear list stops the review.
- **Broken is not missing.** An unreadable file or a broken link is an error. Skipping it could pick another ledger, or a repo list with other privacy settings.
- **Worktrees:** in a linked git worktree, the old place is in the main checkout. Git variables such as `GIT_DIR` don't change that. A worktree whose main checkout can't be found (damaged git data, or a bare repo) needs the variables.
- **Code files** (the rubric, the dashboard, the shipped `local-models.json`) come from the tool's own checkout. A `local-models.json` in the new config folder, or in `ORCH_CONFIG_DIR`, replaces the shipped one.
- **Looking creates nothing.** Folders are made on the first write, readable only by the user.
- **A tool's own setting still wins for that tool:** `AGENTBOARD_LEDGER`, `AGENTBOARD_LOCAL_ROOT`, `LOCAL_LLM_REGISTRY`.
- **The focus timer keeps running during a conflict.** It uses the ledger only to label sessions, so it shows the problem and carries on.

## Amendment 2027-01-01: `ext-agent`, `heavy-slot` and an explicit yes

`bin/ext-agent` and `bin/heavy-slot` are now in this repo. `orch` runs the `ext-agent` next to it, and the worker rule names this checkout's `heavy-slot`.

**Permission (decision 3).**

- **Breaking change: no answer is a no.** Only `"external_agents": true` is a yes. A missing key refuses that repo and no other. A value that is not true or false still makes the whole list invalid.
- **One check, in `lib/external_agents.py`,** for `orch review` and `ext-agent`. The old `ext-agent` had its own, which let everything through when the list was missing or broken.
- **Two aliases for one repo:** both must say yes. A missing answer under either is a no, because it is not a yes.
- **`ext-agent` goes by folder.** Any folder inside a registered repo or its worktrees is that repo. Any other git repo is refused, including one nested inside a registered repo.
- **Outside a git repo** nothing can keep private files out, so `-d` is refused. Without `-d` the agent runs in a new empty folder. The repo list must be valid there too: one rule, no exceptions.
- **A refusal is final.** It exits 2 and starts with `ext-agent: refused:`. `orch review` ends on that line, and only warns on other failures.

**What reaches a prompt.** `ext-agent` adds commit ids instead of ref names, and uses fixed `git log` and `git diff` formats, so the user's git config can't add text. Folders named like secrets or credentials are now left out of the pasted diff, not just files, in any letter case. No git hook runs in the clean checkout: one could copy `.env` into it. `orch review` still sends the task's own branch and base names.

**`heavy-slot`** keeps the old folders (`$TMPDIR/heavy-slots/<n>/pid`), so old and new copies share the limit. New copies look at slots under one file lock, and check a slot again half a second after taking it, because an old copy can still delete it. A slot without a pid is freed after 10 seconds. If `heavy-slot` itself is killed with `kill -9`, the command keeps running and new copies treat the slot as taken until it ends.
