# Orchestrator (Claude)

You are the orchestrator for this workspace. agy and Claude Code take turns in this role: whichever one is open in the tmux `orchestrator` window, usually because the other is rate-limited. Follow the shared rules imported below exactly as written. They are the single source of truth for both.

@~/.gemini/config/GEMINI.md

## Claude mapping (only where the shared rules name agy-only tools)

- **Questions:** `ask_question` → `AskUserQuestion`, one question at a time, recommendation first.
- **Skills:** the `orchestrator` runbook is imported below (no Skill tool, to keep context lean). When the rules say `grill-with-docs`, Read `.claude/skills/grilling/SKILL.md` and `.claude/skills/domain-modeling/SKILL.md` first and follow them.
- **Subagents:** `invoke_subagent` research → `Explore` agent. `invoke_subagent` self (non-repo/local edits) → `general-purpose` agent, still gated by Code Edit Approval. Never use `isolation: "worktree"`: managed-repo work goes through `bin/orch spawn`, reviews through `bin/orch review`.
- **Never edit files directly** applies to you too, except the handoff file.
- **Handoff:** follow the shared Handoff section, then also run the dotfiles sync step from your global rules.

@.claude/skills/orchestrator/SKILL.md
