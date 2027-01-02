"""skills/vendor: every third-party skill is complete, and its source and licence are recorded.

SOURCES and FILES are a separate record, checked by hand against upstream: what is on disk and in the README must
match it. The checks return a list of problems, so the tests below can also show that damaged copies are caught.
"""
import functools
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import unquote

import pytest
from markdown_it import MarkdownIt  # comes with rich

ROOT = Path(__file__).resolve().parent.parent
MP, HL = "LICENSE-mattpocock-skills", "LICENSE-humanlayer-skills"
MP_HEAD = "558baad362af1352fb24c7998d758ba15ed8d581"

# Skill, repo, path in the repo, commit, licence file. One row each in skills/vendor/README.md.
SOURCES = [
    ("code-review", "mattpocock/skills", "skills/engineering/code-review", MP_HEAD, MP),
    ("diagnosing-bugs", "mattpocock/skills", "skills/engineering/diagnosing-bugs", MP_HEAD, MP),
    ("domain-modeling", "mattpocock/skills", "skills/engineering/domain-modeling",
     "d65391149dbb5fe76478e76fa8d5122b2aa5a70e", MP),
    ("pr", "mattpocock/skills", "skills/engineering/pr", MP_HEAD, MP),
    ("pr", "humanlayer/skills", "plugins/show-me/skills/show-me", "bba9d13ab34f0a87f1cc33df4dd196372393ddfc", HL),
    ("tdd", "mattpocock/skills", "skills/engineering/tdd", "de544d8daf3a6da0c6e55fee8b0c136bef0b1b8e", MP),
    ("wizard", "mattpocock/skills", "skills/engineering/wizard", MP_HEAD, MP),
    ("writing-for-agents", "mattpocock/skills", "skills/productivity/writing-for-agents", MP_HEAD, MP),
]
# Every file in each folder, besides its licences.
FILES = {
    "code-review": {"SKILL.md", "agents/openai.yaml"},
    "diagnosing-bugs": {"SKILL.md", "agents/openai.yaml", "scripts/hitl-loop.template.sh"},
    "domain-modeling": {"SKILL.md", "agents/openai.yaml", "ADR-FORMAT.md", "GLOSSARY-FORMAT.md"},
    "pr": {"SKILL.md", "agents/openai.yaml", "CREDITS.md"},
    "tdd": {"SKILL.md", "agents/openai.yaml", "mocking.md", "tests.md"},
    "wizard": {"SKILL.md", "agents/openai.yaml", "template.sh"},
    "writing-for-agents": {"SKILL.md", "agents/openai.yaml", "SKILL-MECHANICS.md"},
}
# sha256 of the whole LICENSE file at the commits above.
LICENCES = {
    MP: "0e7ac423bf2c6e223b7c5b156f8cf72da49d748e56a1641402c31f22ad07dbb5",
    HL: "5f13c18ea00ea5c1384f41745feeca774079164f7f59a92e4ac0899ad217b26f",
}
ONLY_WHEN_ASKED = {"diagnosing-bugs"}
# Skills a text may name that are not in this repo; each mention says "where they exist".
OPTIONAL_SKILLS = {"build-policy"}

MARKDOWN = MarkdownIt("commonmark").enable("table")
# macOS has Ruby, and the test command has no YAML parser.
PARSE_YAML = """puts JSON.generate(JSON.parse(STDIN.read).map { |text|
  begin; [true, YAML.safe_load(text)]; rescue StandardError; [false, nil]; end })"""


@functools.cache
def parse_yaml(text: str):
    """(is it valid, the value)"""
    r = subprocess.run(["ruby", "-rjson", "-ryaml", "-e", PARSE_YAML], input=json.dumps([text]),
                       capture_output=True, check=True, text=True)
    return tuple(json.loads(r.stdout)[0])


def inline_tokens(text: str):
    """The inline parts of a page. Code blocks are not among them."""
    return [t.children for t in MARKDOWN.parse(text) if t.type == "inline"]


def links(parts) -> list[str]:
    return [unquote(t.attrs.get("href", t.attrs.get("src", ""))) for t in parts if t.type in ("link_open", "image")]


def table_rows(text: str) -> list[list]:
    rows = []
    for token in MARKDOWN.parse(text):
        if token.type == "tr_open":
            rows.append([])
        elif token.type == "inline" and token.level and rows and len(rows[-1]) < 6:
            rows[-1].append(token.children)
    return rows[1:]


def check_links(root: Path, page: Path, allowed: list[Path]):
    """Links must lead to files in the allowed places."""
    name = page.relative_to(root)
    for parts in inline_tokens(page.read_text(encoding="utf-8")):
        for link in links(parts):
            if re.match(r"https?://|#", link):
                continue
            target = (page.parent / link.partition("#")[0]).resolve()
            if not any(target == place or target.is_relative_to(place) for place in allowed):
                yield f"{name}: link leads outside: {link}"
            elif not target.is_file():
                yield f"{name}: link to a missing file: {link}"
        for part in parts:
            if part.type == "text" and re.search(r"\]\(|\]\[[^\]]*\]", part.content):
                yield f"{name}: broken link: {part.content}"


def check_skill_names(root: Path, page: Path):
    """A skill it sends the reader to must be here. Only the two phrasings that always mean a skill count."""
    skills = {p.parent.name for p in (root / "skills").rglob("SKILL.md")} | OPTIONAL_SKILLS
    name = page.relative_to(root)
    for parts in inline_tokens(page.read_text(encoding="utf-8")):
        for part, after in zip(parts, [*parts[1:], None]):
            if part.type == "code_inline" and after and re.match(r" skill\b", after.content):
                if part.content not in skills:
                    yield f"{name}: names a skill that isn't here: {part.content}"
        for skill in re.findall(r'Skill tool with "([\w-]+)"', "".join(p.content for p in parts)):
            if skill not in skills:
                yield f"{name}: names a skill that isn't here: {skill}"


def check_skill_file(root: Path, folder: Path):
    name = folder.relative_to(root)
    found = re.match(r"---\n(.*?\n)---\n(.*)", (folder / "SKILL.md").read_text(encoding="utf-8"), re.S)
    if not found:
        yield f"{name}: no frontmatter"
        return
    valid, meta = parse_yaml(found[1])
    if not valid or not isinstance(meta, dict):
        yield f"{name}: frontmatter is not valid YAML"
        return
    if meta.get("name") != folder.name:
        yield f"{name}: name differs from the folder"
    if not isinstance(meta.get("description"), str) or not meta["description"].strip():
        yield f"{name}: no description"
    if meta.get("disable-model-invocation", False) is not (folder.name in ONLY_WHEN_ASKED):
        yield f"{name}: wrong disable-model-invocation"
    if not found[2].strip():
        yield f"{name}: empty body"


def check_readme_table(vendor: Path):
    rows = table_rows((vendor / "README.md").read_text(encoding="utf-8"))
    actual = []
    for skill, repo, path, commit, licence, edits in rows:
        actual.append((links(skill), skill[1].content, links(repo), *("".join(p.content for p in cell)
                       for cell in (repo, path, commit)), links(licence)))
        if not "".join(p.content for p in edits).strip():
            yield f"README: no local edits given for {skill[1].content}"
    expected = [([f"{skill}/SKILL.md"], skill, [f"https://github.com/{repo}"], repo, path, commit, [f"{skill}/{licence}"])
                for skill, repo, path, commit, licence in SOURCES]
    for row in expected:
        if row not in actual:
            yield f"README: no correct row for {row[1]} from {row[3]}"
    if len(actual) != len(expected):
        yield f"README: {len(actual)} rows, not {len(expected)}"


def problems(root: Path) -> list[str]:
    vendor = root / "skills" / "vendor"
    # First, so that nothing below reads a file outside the folder.
    linked = [str(p.relative_to(root)) for p in [vendor, *vendor.rglob("*")] if p.is_symlink()]
    if linked:
        return [f"{path}: is a symlink" for path in linked]
    found = []
    actual = {str(p.relative_to(vendor)) for p in vendor.rglob("*") if p.is_file() and p.name != ".DS_Store"}
    expected = {"README.md"} | {f"{skill}/{file}" for skill, files in FILES.items() for file in files}
    expected |= {f"{skill}/{licence}" for skill, _, _, _, licence in SOURCES}
    found += [f"missing file: {path}" for path in sorted(expected - actual)]
    found += [f"unexpected file: {path}" for path in sorted(actual - expected)]
    here = expected & actual
    for path in sorted(here):
        if (name := Path(path).name) in LICENCES:
            if hashlib.sha256((vendor / path).read_bytes()).hexdigest() != LICENCES[name]:
                found.append(f"{path}: not the upstream licence text")
        elif path.endswith(".yaml") and not parse_yaml((vendor / path).read_text(encoding="utf-8"))[0]:
            found.append(f"{path}: not valid YAML")
        elif path.endswith(".md") and path != "README.md":
            found += check_links(root, vendor / path, [vendor / Path(path).parts[0], vendor / "README.md"])
            found += check_skill_names(root, vendor / path)
            if name == "SKILL.md":
                found += check_skill_file(root, (vendor / path).parent)
    if "README.md" in here:
        found += check_links(root, vendor / "README.md", [vendor])
        found += check_readme_table(vendor)
    # macOS file names ignore case.
    own = {p.parent.name.lower() for p in (root / "skills").glob("*/SKILL.md")}
    found += [f"two skills are called {skill}" for skill in FILES if skill in own]
    if "skills/vendor/README.md" not in [link for parts in inline_tokens((root / "README.md").read_text(encoding="utf-8"))
                                         for link in links(parts)]:
        found.append("the main README doesn't link to skills/vendor/README.md")
    return found


def test_vendor_skills_are_complete_and_recorded():
    assert problems(ROOT) == []


# --- each check catches the damage it is for ---

def replace(path, old, new):
    def change(root):
        text = (root / path).read_text(encoding="utf-8")
        assert old in text
        (root / path).write_text(text.replace(old, new), encoding="utf-8")
    return change


def remove(*paths):
    def change(root):
        for path in paths:
            shutil.rmtree(root / path) if (root / path).is_dir() else (root / path).unlink()
    return change


def append(path, text):
    def change(root):
        with open(root / path, "a", encoding="utf-8") as f:
            f.write(text)
    return change


def write(path, text):
    def change(root):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return change


def symlink(path, target):
    def change(root):
        (root / path).unlink()
        (root / path).symlink_to(target)
    return change


def both(*changes):
    return lambda root: [change(root) for change in changes]


V = "skills/vendor/"
README, TDD, PR = V + "README.md", V + "tdd/SKILL.md", V + "pr/"
TDD_ROW = "| [tdd](tdd/SKILL.md) |"
DAMAGE = {
    "licence and its row removed": (both(remove(PR + HL), replace(README, f"pr/{HL}", f"pr/{MP}")), f"missing file: pr/{HL}"),
    "licences swapped": (lambda r: shutil.copy(r / PR / HL, r / PR / MP), "not the upstream licence"),
    "licence cut short": (replace(V + "tdd/" + MP, "THE SOFTWARE IS PROVIDED", ""), "tdd/LICENSE-mattpocock-skills: not"),
    "skill and its row removed": (both(remove(V + "tdd"), replace(README, TDD_ROW, "")), "missing file: tdd/SKILL.md"),
    "credits removed": (remove(PR + "CREDITS.md"), "missing file: pr/CREDITS.md"),
    "script removed": (remove(V + "diagnosing-bugs/scripts"), "missing file: diagnosing-bugs/scripts"),
    "agent file removed": (remove(V + "wizard/agents/openai.yaml"), "missing file: wizard/agents"),
    "extra file": (write(V + "tdd/notes.md", "x"), "unexpected file: tdd/notes.md"),
    "row links to another skill": (replace(README, "[pr](pr/SKILL.md) |", "[pr](tdd/SKILL.md) |"), "no correct row for pr"),
    "invented path": (replace(README, "`skills/engineering/pr`", "`skills/made-up/pr`"), "no correct row for pr"),
    "zero commit": (replace(README, "de544d8daf3a6da0c6e55fee8b0c136bef0b1b8e", "0" * 40), "no correct row for tdd"),
    "short commit": (replace(README, "de544d8daf3a6da0c6e55fee8b0c136bef0b1b8e", "de544d8"), "no correct row for tdd"),
    "main README link removed": (replace("README.md", "(skills/vendor/README.md)", "(LICENSE)"), "main README"),
    "licence is a symlink": (symlink(V + "tdd/" + MP, "/etc/hosts"), "is a symlink"),
    "absolute link": (append(TDD, "\n[x](/etc/hosts)\n"), "link leads outside"),
    "link out of the skill": (append(TDD, "\n[x](../pr/SKILL.md)\n"), "link leads outside"),
    "plain link": (append(TDD, "\n[x](gone.md)\n"), "missing file: gone.md"),
    "link with a title": (append(TDD, '\n[x](gone.md "Title")\n'), "missing file: gone.md"),
    "link in angle brackets": (append(TDD, "\n[x](<gone file.md>)\n"), "missing file: gone file.md"),
    "reference link": (append(TDD, "\n[x][ref]\n\n[ref]: gone.md\n"), "missing file: gone.md"),
    "reference never defined": (append(TDD, "\n[x][nowhere]\n"), "broken link"),
    "image": (append(TDD, "\n![x](gone.png)\n"), "missing file: gone.png"),
    "broken YAML": (replace(TDD, "name: tdd", 'name: "tdd'), "not valid YAML"),
    "colon in a plain description": (replace(TDD, "Test-driven development.", "Test-driven: x."), "not valid YAML"),
    "wrong name": (replace(TDD, "name: tdd", "name: tddx"), "name differs"),
    "description is a comment": (replace(TDD, "description: ", "description: # "), "no description"),
    "description is a number": (replace(PR + "SKILL.md", '"Use when writing a PR body."', "1"), "no description"),
    "invocation flag removed": (replace(V + "diagnosing-bugs/SKILL.md", "disable-model-invocation: true\n", ""), "invocation"),
    "invocation flag is text": (replace(V + "diagnosing-bugs/SKILL.md", "invocation: true", 'invocation: "true"'), "invocation"),
    "empty body": (write(TDD, "---\nname: tdd\ndescription: x\n---\n\n"), "empty body"),
    "no frontmatter": (write(TDD, "# TDD\n"), "no frontmatter"),
    "broken agent YAML": (write(V + "tdd/agents/openai.yaml", "a: [\n"), "openai.yaml: not valid YAML"),
    "clash with our own skill": (write("skills/TDD/SKILL.md", "x"), "two skills are called tdd"),
    "unknown skill": (append(TDD, "\nSee the `codebase-design` skill.\n"), "isn't here: codebase-design"),
    "unknown skill, by tool": (append(TDD, '\nCall the Skill tool with "codebase-design".\n'), "isn't here: codebase-design"),
}


@pytest.fixture
def copy(tmp_path):
    shutil.copytree(ROOT / "skills", tmp_path / "skills")
    shutil.copy(ROOT / "README.md", tmp_path)
    return tmp_path.resolve()


@pytest.mark.parametrize("damage", DAMAGE)
def test_damage_is_caught(copy, damage):
    change, expected = DAMAGE[damage]
    change(copy)
    assert any(expected in problem for problem in problems(copy)), problems(copy)


def test_code_blocks_are_not_read_as_links_or_skill_names(copy):
    append(TDD, '\n```md\n[x](gone.md)\nthe `nope` skill\n```\n\n`[x](gone.md)`\n')(copy)
    assert problems(copy) == []
