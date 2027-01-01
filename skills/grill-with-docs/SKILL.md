---
name: grill-with-docs
description: Grill the user on a plan, design or decision one question at a time, writing the glossary and ADRs as decisions settle. Use for any 'grill' request, to stress-test a plan, and on every Medium- and Feature-track build.
---

# Grill with docs

Interview the user until you share an understanding of the plan. Track a **design tree** internally: every decision branches into the decisions that hang off it. The **frontier** is every open decision whose prerequisites are settled.

## Before the first question
**Medium track:** start from your own draft plan; no architect call.

**Feature track:** start from the single agy architect call in `build-policy` §1: design options plus the full decision tree with recommendations. If that call already ran for this build, reuse its answer and do not send it again. Resume the same conversation (`ext-agent agy -j architect -n <slug> -r <id> "<question>"`) for mid-grill trade-off consults on a real deadlock and for the end audit. If the agy architect is not installed or out of quota, send the same brief down the architect fallbacks in `external-agents`, which also has the call mechanics.

## One question per turn
Ask exactly ONE question per turn through `AskUserQuestion`, even when the frontier holds several. Pick the most foundational open question first. Each question carries:
1. **The question**, stated plainly so it is obvious what is being decided.
2. **Context:** why it matters and what depends on it.
3. **Recommendation**, with its reasoning; list it first in the options.
4. **Alternatives**, each with its trade-off.

Wait for the answer, recompute the frontier, then ask the next question.

## Facts are your job
Never ask the user for a fact you can look up. Send fact-finding to Codex `-j qa` (or a subagent where `build-policy` §4 says so, such as when Codex is not installed) and keep asking the questions that don't depend on it. Decisions are the user's: put each one to them.

## No code until the plan is confirmed
Write no code files during grilling, not even small probe scripts. If a fact can only be found by running code, add it to the plan as an open item.

## Docs, with permission
Glossary and ADR edits are allowed during grilling, but ask before the first doc write of a session. After that, write them as decisions settle; don't batch them up.
- **Glossary** (`GLOSSARY.md` at the repo root, or the one `GLOSSARY-MAP.md` points to): call out a term that conflicts with the glossary immediately; propose one precise canonical term for a vague or overloaded one; stress-test relationships with concrete edge-case scenarios; check stated behavior against the code and surface contradictions. The glossary holds definitions only, never implementation details. Format: Read `~/.claude/skills/domain-modeling/GLOSSARY-FORMAT.md`.
- **ADR** (`docs/adr/NNNN-slug.md`): only when the decision is hard to reverse, surprising without context **and** the result of a real trade-off. Format: Read `~/.claude/skills/domain-modeling/ADR-FORMAT.md`.
- Create these files lazily, when there is something to write.

## Done
The session is done when the frontier is empty and nothing is silently assumed. Don't act on the plan until the user confirms you share the understanding. On the Medium track, the Codex plan check and the user's OK follow. On the Feature track, the agy audit, the Codex plan check and Gate 1 follow (`build-policy` §1).
