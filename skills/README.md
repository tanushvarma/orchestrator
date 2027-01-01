# Skills

The harness's own skills. Third-party ones are in [vendor](vendor/README.md). The rules that go with them are in [rules](../rules/).

| Skill | What it covers |
| --- | --- |
| [build-policy](build-policy/SKILL.md) | What must happen on a code change: lanes, tracks, gates, reviews, routing |
| [orchestrator](orchestrator/SKILL.md) | How the orchestrator session runs a build with `orch` |
| [external-agents](external-agents/SKILL.md) | How to call agy, Codex, Cursor, CodeRabbit and the Gemini web app, all optional |
| [grill-with-docs](grill-with-docs/SKILL.md) | Settling a plan one question at a time, with glossary and ADRs |
| [handoff](handoff/SKILL.md) | The note that lets a fresh session carry on |
| [local-model](local-model/SKILL.md) | Small text jobs on a local model, optional |

They refer to each other, and to the vendor skills, by their installed place, `~/.claude/skills/<name>/`.

## Credits

Two of these began as skills from [mattpocock/skills](https://github.com/mattpocock/skills) and still hold some of its text. That text is under that repo's MIT licence, not the one in the repo root. Each folder carries the notice, so it can be copied on its own: [grill-with-docs](grill-with-docs/LICENSE-mattpocock-skills), [handoff](handoff/LICENSE-mattpocock-skills).

| Skill | Upstream path | Upstream commit | Changes |
| --- | --- | --- | --- |
| [grill-with-docs](grill-with-docs/SKILL.md) | `skills/productivity/grilling` | `5f1b898d6bba14deb58e3055ae5333753333b245` | Mostly rewritten: one question per turn instead of rounds, with the build policy's tracks. The design tree, the frontier and the finish test are upstream's |
| | `skills/engineering/domain-modeling` | `9ea1c1c10c8cb59cb34d2f9f3c9f20199c144280` | The glossary and ADR rules, shortened |
| | `skills/engineering/grill-with-docs` | `697d4ce9742da558fd1ba6697c8e9775e2e302dd` | The name and `agents/openai.yaml`, edited |
| [handoff](handoff/SKILL.md) | `skills/productivity/handoff` | `4536c43243015826ff5a107fa6379f3f2419ae6c` | Mostly rewritten: fixed place and contents, clipboard, successor session. The argument hint, redaction and reference rules are upstream's, and `agents/openai.yaml` is unchanged |

Each commit is the newest one, as of 2027-01-01, whose version shares the most text with ours.
