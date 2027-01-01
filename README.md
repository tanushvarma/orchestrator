# Let AI agents write the code. You approve the plan and the merge.

orchestrator runs several AI coding agents across your repos from one terminal on your Mac, keeps each one in its own copy of the code, and has a different AI review the result.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-dark.svg">
  <img src="docs/images/hero-light.svg" width="880" alt="Four steps, left to right. You approve the plan. Agents build, each in its own git worktree. Another AI model reviews, read-only, and fixes go back to the agents. You approve the merge as a GitHub pull request.">
</picture>

## What you get

- **Agents that don't collide.** Each worker gets its own [git worktree](https://git-scm.com/docs/git-worktree) (a separate folder for the same repo) and its own branch.
- **A second opinion.** A different AI model reviews the diff, read-only, before you approve it.
- **Long tasks that keep going.** When a worker's context gets too full, a fresh worker takes over from a written note.
- **A privacy switch per repo.** Outside AI tools see a repo only after you say yes for it. No answer means no.
- **One place to look.** A local task list and a live terminal dashboard show what your agents are doing.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/architecture-dark.svg">
  <img src="docs/images/architecture-light.svg" width="880" alt="You approve the plan with the orchestrator session, a Claude session that plans and hands out work. It uses orch, which starts three workers, each in its own git worktree and branch. Their diffs go to optional read-only reviewers: agy, then Codex, and CodeRabbit last on high-risk changes. If you have no Codex, you can choose Cursor with --reviewer cursor. Findings go back to orch for fixes. orch opens a GitHub pull request and you approve the merge. orch keeps a task ledger, which orch hud shows live.">
</picture>

You talk to one Claude Code session, the orchestrator. It plans with you, then uses the `orch` command to start workers, run reviews and open pull requests. You can also type the `orch` commands yourself.

`orch review` runs agy (Antigravity) first, then Codex. Neither sees the other's answer. If you have no Codex, `orch review` stops; run it with `--reviewer cursor` to use Cursor instead. CodeRabbit comes last, only on high-risk changes, and `orch` doesn't start it for you. All of these tools are optional, but `orch review` needs Codex or Cursor.

The two approvals are working rules, not locks. `orch` never merges on its own, but it doesn't ask for confirmation either: whoever runs `orch merge` merges. Tell your orchestrator session to wait for your OK.

### When a worker runs long

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/handoff-dark.svg">
  <img src="docs/images/handoff-light.svg" width="880" alt="A worker's context fills up, passes 200k tokens, and is stopped at 300k. A handoff note holds the brief, commits, a diff summary and the recent log. A fresh worker starts from the note and carries on in the same worktree and branch, with unfinished edits kept. After at most 3 fresh workers in a row, the task pauses for you.">
</picture>

Long sessions re-read a lot of text, which uses up tokens. So `orch` stops a worker at 300k tokens (the dashboard turns gold at 200k), writes a handoff note and starts a fresh worker in the same folder. After 3 fresh workers in a row, the task pauses until you resume it. You can change these numbers in `repos.json`.

### When a repo is private

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/privacy-dark.svg">
  <img src="docs/images/privacy-light.svg" width="880" alt="Repo A is marked external_agents false: orch review refuses it and nothing is sent to any reviewer. Repo B is marked external_agents true: permission is checked at the start, again before agy, and again before Codex. If it changes to false mid-review, the next reviewer does not start.">
</picture>

Every repo in `repos.json` needs an answer: `"external_agents": true` lets outside AI tools (agy, Codex, Cursor) see it, and `false` keeps them out. The example file says `false`, so nothing leaves until you decide. `orch review` and `ext-agent` use the same check, at the start and again right before each tool starts. A missing answer, an unknown repo or a broken repo list also means no, and there is no way around a no. If a repo is listed under two names, both need `true`.

**Breaking change:** a repo without the setting used to count as yes. Now it is refused, and the message names the line to add. Other repos are not affected.

## Quick start

You need the first four items under [Requirements](#requirements). Run `claude` once and sign in first.

**1. Get the code.**

```bash
git clone https://github.com/tanushvarma/orchestrator.git
cd orchestrator
mkdir -p -m 700 ~/.config/orchestrator
cp -n repos.example.json ~/.config/orchestrator/repos.json   # your repo list; -n keeps one you already have
bin/orch --help
```

**2. Add a repo.** Edit the `demo` entry in `~/.config/orchestrator/repos.json`. `path` can be a full path or start with `~/`.

```json
"demo": {
  "name": "demo-project",
  "path": "~/Workspace/demo-project",
  "github": "your-user/demo-project",
  "default_branch": "main",
  "test_cmd": "pytest -q",
  "external_agents": false
}
```

**3. Start a worker.** Read [Safety and cost](#safety-and-cost) first. `spawn` waits until the worker is done. It also adds `.worktrees/` to your repo's `.git/info/exclude`, so git ignores the worker folders.

```bash
bin/orch status
bin/orch spawn demo say-hello --brief "Add hello.txt with one friendly line, then commit it."
bin/orch diff demo-say-hello --full
```

To watch it work, run `bin/orch hud` in a second terminal.

**4. Ask for changes.**

```bash
bin/orch resume demo-say-hello --feedback "Make the line shorter."
```

**5. Review it and open a pull request.** First change `"external_agents"` to `true` in `repos.json`, or the review is refused. That lets `orch review` send this repo's code to the outside reviewers you have installed. The review needs Codex, or Cursor if you add `--reviewer cursor`. The pull request needs `gh` and a GitHub `origin` remote.

```bash
bin/orch review demo-say-hello
bin/orch merge demo-say-hello --open   # opens the PR and stops there
```

Without `--open`, `orch merge` opens the PR **and merges it**. Then it deletes the branch on GitHub, the worktree and your local branch.

**Don't want it?** This deletes the task's worktree and branch, including unsaved work:

```bash
bin/orch cleanup demo-say-hello
```

### Where your files live

| What | Folder | To use another folder, set |
| --- | --- | --- |
| Config: `repos.json`, and your own `local-models.json` if you want one | `~/.config/orchestrator/` | `ORCH_CONFIG_DIR` |
| State: the task list, logs and handoff notes | `~/.local/state/orchestrator/` | `ORCH_STATE_DIR` |

Both stay on your machine. The variables take a full path or one that starts with `~/`.

**Older setups keep working.** The tools also look in the repo folder, and go by two files: `repos.json` for config and `state/ledger.json` (the task list) for state. Whichever place has the file is used. An old `state/` folder without a ledger is used only if the new folder doesn't exist yet. If both places have their own copy, every tool that needs it stops and names the two files. Keep one, or set the variable.

**Keep the checkout whole.** The tools share code in `lib/`, so a copied `bin/orch` won't run. To have one on your `PATH`, link to it: `ln -s "$PWD/bin/orch" ~/.local/bin/orch`. The full rules are in [ADR 0018](docs/adr/0018-publish-the-complete-harness.md#amendment-2027-01-01-where-config-and-state-live).

## Safety and cost

- **Workers run with permission prompts off.** They can run commands, edit files and use the network as you, without asking. Only give them code and briefs you trust.
- **The blocked commands are not a sandbox.** `orch` blocks `git push`, `gh pr create`, `gh pr merge` and `kaggle` in workers. That stops simple mistakes. It does not stop a script that does the same thing.
- **A worktree is not a wall.** It keeps changes apart. It doesn't stop a worker from reading or changing other files on your Mac.
- **The privacy switch covers `orch review` and `ext-agent` only.** It can't stop a worker or you from starting `codex` or `agy` directly. Workers are Claude Code sessions, so what they read still goes to Claude. `orch merge` still pushes the branch to GitHub.
- **Reviewers see more than the diff.** They also get the task brief and commit titles. Codex and Cursor can open other files in the worktree, and may be able to read other files on your Mac too. Read-only stops them from changing files, not from reading them.
- **It uses your own accounts.** Every worker, handoff and review counts against your plans or API bills. One `spawn` can use up to four workers in a row: the first, plus three handoffs.

## Commands

| Command | What it does |
| --- | --- |
| `orch status` | Lists your repos and open tasks (`--all` adds finished ones). |
| `orch spawn <repo> <name> --brief "..."` | Starts a worker on a new worktree and branch. The task is called `<repo>-<name>`. |
| `orch bg <repo> "<prompt>"` | Starts a background Claude session (`claude --bg`) in the repo folder itself, named `<repo> · <title>` so it reads clearly in agent view. The title comes from `--name` or a short Haiku summary. `--dry-run` only prints the command. |
| `orch resume <task> --feedback "..."` | Sends feedback to the worker, or to a fresh one if the old one is over budget. |
| `orch diff <task>` | Shows the task's commits and changed files (`--full` shows the whole diff). |
| `orch review <task>` | Runs agy, then Codex. `--reviewer cursor` uses Cursor instead. `--reviewer both` is kept for compatibility: it needs Codex and runs both. |
| `orch merge <task>` | Pushes the branch, opens a PR and merges it, then deletes the GitHub branch, the worktree and the local branch. `--open` stops after opening the PR and deletes nothing. |
| `orch cleanup <task>` | Deletes the worktree and branch of a task you don't want. |
| `orch hud` | Opens the live dashboard (`bin/orch-hud`) of workers, subagents, reviewers and local-model runs. |

`orch` is `bin/orch`. The repo also has these tools:

| Tool | What it does |
| --- | --- |
| `bin/agentboard` | Live view of token use and plan limits for Claude Code, Codex, agy, the Gemini web app and the local model. |
| `bin/context-guard` | A Claude Code hook that warns a session at 200k tokens and tells it to hand off at 300k. You add it to your own Claude settings. The 300k message points to `~/.claude/skills/handoff/SKILL.md`, which isn't in this repo yet. |
| `bin/ask-local` | Sends a prompt to a local llama.cpp model from `local-models.json`, or opens a full-screen chat, so agents and scripts can do small text jobs offline. |
| `bin/ext-agent` | Gives one read-only task to agy, Codex or Cursor and saves the prompt and the answer in `~/.claude/ext-agents`, readable only by you. In a git repo the tool gets a clean checkout of the last commit, without ignored or untracked files. Outside one it gets an empty folder, and `-d` is refused. Codex jobs ask agy first. The options are at the top of the file. |
| `bin/heavy-slot` | Runs a heavy command, such as training or a big test suite, when one of two machine-wide slots is free: `bin/heavy-slot -- <cmd>`. Set `HEAVY_SLOTS` or `-n` for another number. `orch` tells every worker to use it. |
| `bin/focus` | A pomodoro timer for the tmux status bar. Adds finished focus periods to a daily Markdown note. |

`bin/orch` and `bin/heavy-slot` are plain Python, and `bin/ext-agent` is a zsh script that needs `python3` too. `orch-hud`, `agentboard`, `ask-local` and `focus` are single-file [uv scripts](https://docs.astral.sh/uv/guides/scripts/) that fetch what they need on first run.

## Requirements

macOS only for now.

- `git`
- Python 3.10 or newer as `python3`. The version that comes with macOS can be too old (3.9 fails).
- [`uv`](https://docs.astral.sh/uv/), for the dashboard, the other tools and the tests.
- `claude` (Claude Code), signed in. It runs the workers.

Only if you want the feature:

- `codex`: the main reviewer.
- `cursor-agent` (Cursor CLI): the reviewer to use if you have no Codex, with `--reviewer cursor`.
- `agy` (Antigravity): design and first review (its PRO model) and research (FLASH). `orch review` calls it through `bin/ext-agent`. Without agy, `orch` prints a warning and goes on to Codex.
- `gh`: opens and merges pull requests.
- `llama-server` (llama.cpp) and local GGUF models: for `ask-local`.
- `tmux`, `osascript` and `spotify_player`: for `bin/focus` only. Set `FOCUS_NOTES_DIR` (default `~/Notes`) to choose where its daily notes go.

### Coming next

Planned, not built yet. Progress is in [issue #18](../../issues/18).

- `orch setup` and `orch doctor`, to install everything and check it
- a choice of permission mode for workers
- Claude as a fallback reviewer
- the owner's rules and skills in this repo
- support for Herder and T3 Code
- helper agents

## Lanes and tracks

Bigger changes get more checks. These are the owner's working rules ([ADR 0015](docs/adr/0015-rule-layering-build-policy-and-lanes.md)). `orch` doesn't enforce them.

| Lane or track | When | Steps |
| --- | --- | --- |
| **Experiment lane** | `exp/*` branches or `experiments/` | No approvals or PR, until the code moves into shared code. |
| **Small track** | 3 files or fewer | Plan → your OK → build → review |
| **Medium track** | More than 3 files | Draft plan → grilling → Codex checks the plan → your OK → build → review |
| **Feature track** | Changes an interface, the data model or the architecture, or touches high-risk code | agy design → grilling and a decision record → agy checks the grilling and the plan while Codex checks the plan against the code → your OK → build → review → your OK on the final diff |

- **Review** is one pass: agy (PRO), then Codex (extra-high effort). High-risk code also gets CodeRabbit at the end.
- **Grilling** means the orchestrator asks you questions, one at a time, until the plan is clear.
- **High-risk code** ("correctness-core" in the docs) is code whose bugs quietly give wrong results, such as metrics, data splits and scoring.
- If a Small or Medium change also fits Feature, it is Feature.
- Outside the experiment lane, every change lands through a GitHub PR after approval.

## Design

The reasons behind the design are in short decision records (ADRs) in [`docs/adr/`](docs/adr/). They cover the read-only reviewers, the dashboard, handoffs, the focus timer, the local model and more. Good ones to start with:

- [ADR 0009](docs/adr/0009-return-to-tmux-orch.md): the current workspace (tmux and `orch`). ADRs [0007](docs/adr/0007-t3-code-native-orchestration.md) and [0008](docs/adr/0008-herder-orchestration.md) were tried and replaced.
- [ADR 0010](docs/adr/0010-absolute-token-context-budget.md): the token budget.
- [ADR 0014](docs/adr/0014-claude-orchestrates-agy-architects.md) and [ADR 0016](docs/adr/0016-agy-first-check-before-codex.md): which agent does what, and why agy reviews first.
- [ADR 0015](docs/adr/0015-rule-layering-build-policy-and-lanes.md): the build policy.
- [ADR 0018](docs/adr/0018-publish-the-complete-harness.md): the plan for publishing the full setup.

Terms are explained in [`GLOSSARY.md`](GLOSSARY.md). Ideas for the setup wait in [`docs/harness-backlog.md`](docs/harness-backlog.md) for the next batch, at most one every two weeks.

## Tests

```bash
uv run --with pytest --with rich --with textual pytest -q tests
```

### Checks

CI runs two checks on every pull request and every push to `main`. To run both locally:

```bash
uv run --with pytest --with rich --with textual --with pytest-xdist pytest -q -n auto tests
tools/leak-check --base origin/main
```

`tools/leak-check` looks for home paths, keys and AI attribution in tracked files (`git add` new ones first). `--base` also checks every commit since that ref, because a leak that a later commit removes is still public; `--all` checks the whole history. It prints the place and the rule, never the text it found.

If a finding is in a commit that can't be rewritten and you accept it, add `<full commit id> <rule>  # reason` to `.leak-check-allow` and commit that file. It clears only that rule in that commit, never a current file.

`--terms FILE` also looks for your own private words, such as client or project names, one per line. Keep that list outside the repo; CI does not have it, so run this before you push.

## Licence

MIT. See [LICENSE](LICENSE).
