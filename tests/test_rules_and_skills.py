"""rules/ and skills/: nothing personal, no model versions, and everything the text refers to exists.

Each check takes a text and returns the problems in it, so the planted examples below prove that it
really fails. A code span that starts with a lower-case word must be a skill, a command or a listed
word, so a misspelled name is a failure too.
"""
import argparse
import importlib.util
import re
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"
OWN = ROOT / "skills"
VENDOR = OWN / "vendor"
SKILLS = sorted(p.name for p in OWN.iterdir() if p.is_dir() and p != VENDOR)
VENDOR_SKILLS = {p.name for p in VENDOR.iterdir() if p.is_dir()}

INSTRUCTIONS = sorted([*(ROOT / "rules").glob("*.md"), *(f for s in SKILLS for f in (OWN / s).rglob("*.md"))])
ALL_TEXTS = sorted([*INSTRUCTIONS, OWN / "README.md", *(f for s in SKILLS for f in (OWN / s).rglob("*.yaml"))])

# Commands the text uses that a later PR adds to bin/. Delete an entry when its file arrives.
PENDING = {"ext-agent", "heavy-slot", "orch-claude"}

# Commands from outside this repo.
EXTERNAL = {"awk", "claude", "coderabbit", "codex", "gh", "git", "llama-server", "pbcopy", "sleep"}
# Lower-case code spans that are values or tool names, not commands.
WORDS = {"architect", "before", "computer", "denied", "find", "general-purpose", "navigate", "neon-xhigh",
         "opus", "ready", "stopped", "xhigh"}
OTHER_FLAGS = {"--use-credits"}  # coderabbit

# Places under the home folder that the tools create or the user fills in.
HOME_PLACES = re.compile(
    r"~/(?:\.config/orchestrator/(?:repos\.json)?"
    r"|\.local/state/orchestrator/(?:ledger\.json|handoffs/)"
    r"|\.claude/(?:handoff/(?:<repo>/)?|ext-agents/(?:usage\.log|gemini-web-usage\.txt)?))")
# Relative paths that exist in the user's repos or at run time, not here.
RUNTIME_PATHS = {".claude/agents/", ".git/info/exclude", "GLOSSARY-MAP.md", "docs/adr/NNNN-slug.md", "experiments/",
                 "handoff/", "handoff/LATEST.md", "handoff/YYYY-MM-DD-HHMM.md", "repos.json", "usage.log"}

NAME = re.search(r"^Copyright \(c\) \d+ (.+)$", (ROOT / "LICENSE").read_text(encoding="utf-8"), re.M)[1]
PERSONAL = {
    "owner's name": re.compile("|".join(re.escape(word) for word in NAME.split()), re.I),
    "home path": re.compile(r"/(?:Users|home)/\w|[A-Za-z]:\\+Users\\"),
    "e-mail address": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
}
FAMILY = r"(?:claude|opus|sonnet|haiku|fable|gemini|neon|helium|flash|pro|gpt|codex|composer|qwen|llama)"
VERSION = re.compile(
    rf"(?<![a-z]){FAMILY}[\s_-]?v?\d[\w.]*|\d+\.\d+[\s_-]{FAMILY}(?![a-z])|(?<![\w.])\d+b(?!\w)", re.I)


def orch_parser() -> dict[str, set[str]]:
    """Subcommand -> its flags, from the parser that bin/orch itself builds."""
    loader = SourceFileLoader("orch_for_rules", str(BIN / "orch"))
    spec = importlib.util.spec_from_file_location("orch_for_rules", str(BIN / "orch"), loader=loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules["orch_for_rules"] = module
    loader.exec_module(module)

    class Built(Exception):
        pass

    def stop(parser, *_args, **_kwargs):
        raise Built(parser)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(argparse.ArgumentParser, "parse_args", stop)
        with pytest.raises(Built) as built:
            module.main()
    subs = next(a for a in built.value.args[0]._actions if isinstance(a, argparse._SubParsersAction))
    return {name: set(sub._option_string_actions) for name, sub in subs.choices.items()}


ORCH = orch_parser()
FLAG = re.compile(r"(?<![\w-])--?[a-zA-Z][\w-]*")


def code(text: str) -> list[str]:
    """Code spans, plus the commands in bash blocks with continued lines joined and comments cut."""
    blocks = re.findall(r"^[ \t]*```bash\n(.*?)^[ \t]*```", text, re.M | re.S)
    lines = [re.sub(r"\s+#.*", "", line).strip() for b in blocks for line in re.sub(r"\\\n", " ", b).splitlines()]
    prose = re.sub(r"^[ \t]*```.*?^[ \t]*```", "", text, flags=re.M | re.S)
    return [*re.findall(r"`([^`\n]+)`", prose), *filter(None, lines)]


def personal_problems(text: str) -> list[str]:
    return [label for label, pattern in PERSONAL.items() if pattern.search(text)]


def version_problems(text: str) -> list[str]:
    return [f"model version: {m[0]}" for m in VERSION.finditer(text)]


def skill_file_exists(name: str, rest: str) -> bool:
    return any((base / name / rest).exists() for base in (OWN, VENDOR) if name in SKILLS or name in VENDOR_SKILLS)


def path_problems(text: str, folder: Path = ROOT) -> list[str]:
    problems = []
    for path in re.findall(r"~/[\w./<>-]*", text):
        path = path.rstrip(".")
        skill = re.fullmatch(r"~/\.claude/skills/([^/]+)/?(.*)", path)
        if skill:
            ok = skill[1] == "<name>" or skill_file_exists(skill[1], skill[2])
        else:
            ok = HOME_PLACES.fullmatch(path)
        if not ok:
            problems.append(f"no such place: {path}")
    for span in code(text):
        if re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*(?:/|\.(?:md|json|yaml|py|log|txt))", span) and span not in RUNTIME_PATHS:
            if not span.startswith(".") and not any((base / span).exists() for base in (ROOT, folder)):
                problems.append(f"no such file: {span}")
    for link in re.findall(r"\]\(([^)\s#]+)", text):
        if not re.match(r"[a-z]+:", link) and not (folder / link).exists():
            problems.append(f"broken link: {link}")
    for number in re.findall(r"\bADRs? (\d{4})", text):
        if not list((ROOT / "docs" / "adr").glob(f"{number}-*.md")):
            problems.append(f"no such ADR: {number}")
    sections = re.findall(r"^## (\d+)\.", (OWN / "build-policy" / "SKILL.md").read_text(encoding="utf-8"), re.M)
    problems += [f"no such build-policy section: {n}" for n in re.findall(r"§(\d+)", text) if n not in sections]
    return problems


def command_problems(text: str) -> list[str]:
    problems = []
    ask_local = set(FLAG.findall((BIN / "ask-local").read_text(encoding="utf-8")))
    for span in code(text):
        span = span.removeprefix("! ")
        slash = re.fullmatch(r"/([a-z][\w-]*)", span)
        if slash and slash[1] not in {*SKILLS, *VENDOR_SKILLS}:
            problems.append(f"no such slash command: {span}")
        if span.startswith("--") and span.split()[0] not in set().union(*ORCH.values(), ask_local, OTHER_FLAGS):
            problems.append(f"unknown flag: {span}")
        word = re.match(r"[a-z][a-z0-9-]*(?=\s|$)", span)
        if not word:
            continue
        name = word[0]
        if name not in {*SKILLS, *VENDOR_SKILLS, *PENDING, *EXTERNAL, *WORDS} and not (BIN / name).is_file():
            problems.append(f"unknown skill or command: {name}")
        if name == "ask-local":
            problems += [f"ask-local has no {f}" for f in FLAG.findall(span) if f not in ask_local]
    return problems


def orch_problems(text: str) -> list[str]:
    # Prose too: write `orch` in backticks when a word that is not a subcommand follows.
    problems = [f"no such orch subcommand: {name}"
                for name in re.findall(r"(?<![\w/.-])orch[ \t]+([a-z][\w-]*)", text) if name not in ORCH]
    for span in code(text):
        used = re.match(r"orch\s+([a-z][\w-]*)(.*)", span)
        if used and used[1] in ORCH:
            problems += [f"orch {used[1]} has no {f}" for f in FLAG.findall(used[2]) if f not in ORCH[used[1]]]
    return problems


def label(path: Path) -> str:
    return str(path.relative_to(ROOT))


@pytest.mark.parametrize("skill", SKILLS)
def test_skill_has_matching_name_and_a_description(skill):
    block = re.match(r"---\n(.*?)\n---\n", (OWN / skill / "SKILL.md").read_text(encoding="utf-8"), re.S)
    assert block, "no frontmatter"
    assert re.search(rf"^name: {skill}$", block[1], re.M)
    assert re.search(r"^description: (?:>-\n  )?\w", block[1], re.M)
    for value in re.findall(r"^[\w-]+: (?![\"'>|])(.*)", block[1], re.M):
        assert ": " not in value and " #" not in value, f"not valid YAML without quotes: {value}"


def test_readme_lists_exactly_the_skills_here():
    table = (OWN / "README.md").read_text(encoding="utf-8").partition("## Credits")[0]
    assert sorted(re.findall(r"^\| \[([\w-]+)\]", table, re.M)) == SKILLS


@pytest.mark.parametrize("path", ALL_TEXTS, ids=label)
def test_nothing_personal_and_no_model_versions(path):
    text = path.read_text(encoding="utf-8")
    assert personal_problems(text) + version_problems(text) == []


@pytest.mark.parametrize("path", INSTRUCTIONS, ids=label)
def test_everything_mentioned_exists(path):
    text = path.read_text(encoding="utf-8")
    assert path_problems(text, path.parent) + command_problems(text) + orch_problems(text) == []


def test_readme_links_work():
    text = (OWN / "README.md").read_text(encoding="utf-8")
    assert [p for p in path_problems(text, OWN) if p.startswith("broken link")] == []


@pytest.mark.parametrize("name", sorted(PENDING))
def test_pending_command_is_still_missing(name):
    assert not (BIN / name).exists(), f"bin/{name} is here now: delete it from PENDING"


@pytest.mark.parametrize("check, planted", [
    (personal_problems, f"ask {NAME.split()[0]} first"),
    (personal_problems, f"github.com/{NAME.replace(' ', '').lower()}/x"),
    (personal_problems, "see /Users/" + "someone/notes"),
    (personal_problems, "see /home/" + "someone/notes"),
    (personal_problems, "write to someone@example.com"),
    (version_problems, "use Opus 9"),
    (version_problems, "use claude-sonnet-9-1"),
    (version_problems, "use GPT-9.1"),
    (version_problems, "the 9.1 Pro model"),
    (version_problems, "the 9B cannot read files"),
    (path_problems, "Read `~/.claude/skills/no-such-skill/SKILL.md`"),
    (path_problems, "Read `~/.claude/skills/handoff/NO-SUCH.md`"),
    (path_problems, "see ~/Workspace/orchestrator/bin"),
    (path_problems, "see `docs/no-such.md`"),
    (path_problems, "see [this](no-such.md)"),
    (path_problems, "why: ADR 9999"),
    (path_problems, "see `build-policy` §9"),
    (command_problems, "load the `no-such-skill` skill"),
    (command_problems, "type `/no-such-skill`"),
    (command_problems, "run `no-such-command --now`"),
    (command_problems, "```bash\nno-such-command\n```"),
    (command_problems, "pass `--no-such-flag`"),
    (command_problems, "run `ask-local --no-such-flag`"),
    (orch_problems, "run `orch frobnicate`"),
    (orch_problems, "run orch frobnicate"),
    (orch_problems, "run `orch spawn <repo> <slug> --no-such-flag`"),
    (orch_problems, "run `orch diff <task-id> --force-fresh`"),
    (orch_problems, "```bash\norch spawn a b \\\n  --no-such-flag\n```"),
])
def test_checks_catch_a_planted_problem(check, planted):
    assert check(planted)


@pytest.mark.parametrize("check, fine", [
    (version_problems, "an Opus worker, then Codex at `xhigh`, within 300k tokens"),
    (path_problems, "Read `~/.claude/skills/domain-modeling/ADR-FORMAT.md` and `docs/harness-backlog.md` (ADR 0018, §2)"),
    (command_problems, "the `tdd` skill, `orch status`, `ask-local --status` and `ext-agent codex -j qa`"),
    (orch_problems, "`orch` hands it on; run `orch diff <task-id> --full`"),
])
def test_checks_accept_good_text(check, fine):
    assert check(fine) == []
