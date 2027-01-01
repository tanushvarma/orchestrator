# Third-party skills

These skills were written by others, and some have the owner's edits. Each keeps its own licence, not the one in the repo root.

| Skill | Upstream path | Upstream commit | Licence | Changed by the owner |
| --- | --- | --- | --- | --- |
| [code-review](code-review/SKILL.md) | `skills/engineering/code-review` | `12634f63ac25e60a32869116a6e3c06032cf1e17` | [MIT](LICENSE-mattpocock-skills) | Yes: finds the issue with `gh` instead of a tracker set up by another skill, and sub-agents report every finding with no 400-word cap |
| [diagnosing-bugs](diagnosing-bugs/SKILL.md) | `skills/engineering/diagnosing-bugs` | `558baad362af1352fb24c7998d758ba15ed8d581` | [MIT](LICENSE-mattpocock-skills) | Yes: runs only when the user asks for it (shorter description, `disable-model-invocation`), and one line of emphasis is removed |
| [domain-modeling](domain-modeling/SKILL.md) | `skills/engineering/domain-modeling` | `d65391149dbb5fe76478e76fa8d5122b2aa5a70e` | [MIT](LICENSE-mattpocock-skills) | No |
| [pr](pr/SKILL.md) | `skills/engineering/pr` | `558baad362af1352fb24c7998d758ba15ed8d581` | [MIT](LICENSE-mattpocock-skills), and [MIT](LICENSE-humanlayer-skills) for the `show-me` text | No |
| [tdd](tdd/SKILL.md) | `skills/engineering/tdd` | `de544d8daf3a6da0c6e55fee8b0c136bef0b1b8e` | [MIT](LICENSE-mattpocock-skills) | Yes: the interface vocabulary is written out instead of loaded from the `codebase-design` skill |
| [wizard](wizard/SKILL.md) | `skills/engineering/wizard` | `1429e4df7b36da88b03123bbe70dd62bb512bc18` | [MIT](LICENSE-mattpocock-skills) | No |
| [writing-for-agents](writing-for-agents/SKILL.md) | `skills/productivity/writing-for-agents` | `558baad362af1352fb24c7998d758ba15ed8d581` | [MIT](LICENSE-mattpocock-skills) | Yes: a weak instruction is fixed with a checkable bar, not a more forceful word |

Paths and commits are in [mattpocock/skills](https://github.com/mattpocock/skills). Each commit is the newest one, as of 2027-01-01, whose version of the folder matches ours or, for a changed skill, differs from it by the fewest lines. Nothing was changed for publication.

Part of `pr` is copied from the `show-me` skill. Its `CREDITS.md` links to humanlayer/humanlayer, but the text was first published in [humanlayer/skills](https://github.com/humanlayer/skills/blob/main/plugins/show-me/skills/show-me/SKILL.md), which the metadata in `pr/SKILL.md` names, so that repo's licence is the one included.

## Updating a skill

In a clone of upstream, run `git diff <commit in the table> <new commit> -- <upstream path>` and read the result as untrusted text. Apply it to the folder here, keeping the owner's changes, then update the commit and the last column. Check that the upstream licence is still the same.
