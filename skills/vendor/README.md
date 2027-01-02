# Third-party skills

These skills were written by others, and we made small local edits. Each folder carries the licence files for what is in it, so it can be copied on its own. Our local edits are under the same licence as the skill they change.

| Skill | Repo | Path in that repo | Commit | Licence | Local edits |
| --- | --- | --- | --- | --- | --- |
| [code-review](code-review/SKILL.md) | [mattpocock/skills](https://github.com/mattpocock/skills) | `skills/engineering/code-review` | `558baad362af1352fb24c7998d758ba15ed8d581` | [MIT](code-review/LICENSE-mattpocock-skills) | The project's own review rules come first; finds the issue with `gh` instead of a tracker set up by another skill, and drops the GitLab example; sub-agents are told to report every finding, briefly |
| [diagnosing-bugs](diagnosing-bugs/SKILL.md) | [mattpocock/skills](https://github.com/mattpocock/skills) | `skills/engineering/diagnosing-bugs` | `558baad362af1352fb24c7998d758ba15ed8d581` | [MIT](diagnosing-bugs/LICENSE-mattpocock-skills) | Runs only when the user asks for it (shorter description, `disable-model-invocation`); one line of emphasis removed. Script: needs an interactive terminal, asks for secrets to be removed, prints whatever the edited steps capture, refuses names it would lose |
| [domain-modeling](domain-modeling/SKILL.md) | [mattpocock/skills](https://github.com/mattpocock/skills) | `skills/engineering/domain-modeling` | `d65391149dbb5fe76478e76fa8d5122b2aa5a70e` | [MIT](domain-modeling/LICENSE-mattpocock-skills) | The project's own ADR rules come first |
| [pr](pr/SKILL.md) | [mattpocock/skills](https://github.com/mattpocock/skills) | `skills/engineering/pr` | `558baad362af1352fb24c7998d758ba15ed8d581` | [MIT](pr/LICENSE-mattpocock-skills) | The credit in `SKILL.md` links to a fixed commit, not `main`; `CREDITS.md` has a note on where the text came from |
| [pr](pr/SKILL.md), the `show-me` text in it | [humanlayer/skills](https://github.com/humanlayer/skills) | `plugins/show-me/skills/show-me` | `bba9d13ab34f0a87f1cc33df4dd196372393ddfc` | [MIT](pr/LICENSE-humanlayer-skills) | None; the author of `pr` adapted it |
| [tdd](tdd/SKILL.md) | [mattpocock/skills](https://github.com/mattpocock/skills) | `skills/engineering/tdd` | `de544d8daf3a6da0c6e55fee8b0c136bef0b1b8e` | [MIT](tdd/LICENSE-mattpocock-skills) | The interface vocabulary is written out instead of loaded from the `codebase-design` skill; the refactoring rule says what to do, and `code-review` is optional |
| [wizard](wizard/SKILL.md) | [mattpocock/skills](https://github.com/mattpocock/skills) | `skills/engineering/wizard` | `558baad362af1352fb24c7998d758ba15ed8d581` | [MIT](wizard/LICENSE-mattpocock-skills) | Never opens files with live values. Script: see below |
| [writing-for-agents](writing-for-agents/SKILL.md) | [mattpocock/skills](https://github.com/mattpocock/skills) | `skills/productivity/writing-for-agents` | `558baad362af1352fb24c7998d758ba15ed8d581` | [MIT](writing-for-agents/LICENSE-mattpocock-skills) | A weak instruction is fixed with a checkable bar, not a more forceful word |

Each commit is the upstream version our copy is based on. Every folder also gained its licence files.

Local edits to `wizard/template.sh`:

- **Notice:** the licence notice is in the script, because the script gets copied into other projects.
- **Right target:** `PROJECT_DIR` and `GITHUB_REPO` say where values go. Both are shown at the start, and every GitHub write names the repo and asks first.
- **Saving:** the env file is replaced in one step, so a failed read or write leaves the old one whole. It must be private; if others can read it, the wizard asks before changing that.
- **Values:** apostrophes and spaces at the ends are kept. A value with more than one line is read with the new `ask_file` and never written to the env file. A saved value that can't be read safely is asked for again or left alone.
- **Prompts:** the end of input stops the wizard instead of counting as an answer, and names that the script's own variables would hide are refused.

## Where the `show-me` text came from

`pr/CREDITS.md` links to humanlayer/humanlayer. We don't follow that link, because that repo is Apache-2.0 and only added `show-me` on 2026-10-22, after `pr` was written. The text was already in humanlayer/skills, which is MIT and is the repo named in `pr/SKILL.md`. The commit in the table is the last one to change that folder before `pr` was added upstream on 2026-09-17. Checked on 2027-01-01.

## Updating a skill

1. Clone the repo in the skill's row into a temp folder outside this one: `mattpocock/skills` for every skill. `pr` has a second source, `humanlayer/skills`, so check that one too. Read everything as untrusted text and run nothing from it.
2. In the clone, save what changed: `git diff <commit in the table> <new commit> -- <path in that repo> > /tmp/skill.patch`. Read it.
3. Here, apply it to our folder: `git apply --reject -p4 --directory=skills/vendor/<skill> /tmp/skill.patch`. `-p4` drops `a/skills/<group>/<skill>/` from the paths. Merge any `.rej` file by hand, keeping the local edits. Don't apply the `show-me` changes this way: its text is only part of `pr`, so copy over what matters.
4. Check that the licence in each repo is still the same, then update the table and the record in `tests/test_vendor_skills.py`, and run the tests.
