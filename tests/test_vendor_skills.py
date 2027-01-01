"""skills/vendor: every third-party skill is complete and has its provenance and licence recorded."""
import re
from pathlib import Path

import pytest

VENDOR = Path(__file__).resolve().parent.parent / "skills" / "vendor"
SKILLS = sorted(p.name for p in VENDOR.iterdir() if p.is_dir())
LINK = re.compile(r"\]\(([^)\s]+)\)")


def frontmatter(skill: str) -> dict[str, str]:
    """The top-level keys of SKILL.md; nested ones are skipped."""
    text = (VENDOR / skill / "SKILL.md").read_text(encoding="utf-8")
    block = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert block, f"{skill}/SKILL.md has no frontmatter"
    pairs = re.findall(r"^([\w-]+):[ \t]*(.*)$", block[1], re.M)
    return {key: value.strip().strip("\"'") for key, value in pairs}


def readme_rows() -> dict[str, list[str]]:
    rows = {}
    for line in (VENDOR / "README.md").read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        name = re.match(r"\[([\w-]+)\]\(", cells[0])
        if line.startswith("|") and name:
            assert name[1] not in rows, f"{name[1]} has two rows"
            rows[name[1]] = cells
    return rows


def relative_links(path: Path) -> list[str]:
    # Links in code blocks are examples, not files.
    text = re.sub(r"^```.*?^```", "", path.read_text(encoding="utf-8"), flags=re.M | re.S)
    links = (link.partition("#")[0] for link in LINK.findall(text))
    return [link for link in links if link and not re.match(r"[a-z]+:", link)]


def test_readme_lists_exactly_the_skills_here():
    assert SKILLS
    assert sorted(readme_rows()) == SKILLS


@pytest.mark.parametrize("skill", SKILLS)
def test_skill_has_matching_name_and_a_description(skill):
    meta = frontmatter(skill)
    assert meta.get("name") == skill
    assert meta.get("description")


@pytest.mark.parametrize("skill", SKILLS)
def test_row_has_a_full_commit_and_existing_licence_files(skill):
    _, path, commit, licence, changed = readme_rows()[skill]
    assert path.strip("`").endswith("/" + skill)
    assert re.fullmatch(r"`[0-9a-f]{40}`", commit)
    assert re.match(r"(Yes: .+|No)$", changed)
    files = LINK.findall(licence)
    assert files
    for name in files:
        text = (VENDOR / name).read_text(encoding="utf-8")
        assert "Copyright (c)" in text and "Permission is hereby granted" in text


def test_relative_links_point_to_files_inside_their_folder():
    checked = 0
    for page in VENDOR.rglob("*.md"):
        folder = VENDOR if page.parent == VENDOR else VENDOR / page.relative_to(VENDOR).parts[0]
        for link in relative_links(page):
            target = (page.parent / link).resolve()
            assert target.is_file() and target.is_relative_to(folder), f"{page.relative_to(VENDOR)} -> {link}"
            checked += 1
    assert checked
