"""rules/ and skills/: nothing personal, no model versions, and everything the text refers to exists.

Each check takes a text and returns the problems in it, so the planted examples below prove that it
really fails. Code that starts with a lower-case word must be a skill, a command or a listed word, so
a misspelled name is a failure too.

Not checked, because it would mean guessing: the flags of commands that aren't in this repo (and of
those in PENDING), commands inside a quoted "$(...)", and paths with an unusual file extension.
"""
import argparse
import ast
import hashlib
import importlib.util
import re
import shlex
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest
from test_vendor_skills import LICENCES, MARKDOWN, MP, parse_yaml

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"
OWN = ROOT / "skills"
VENDOR = OWN / "vendor"
# Written out, so that a deleted file is a failure and not just one check fewer.
RULES = ["global.md", "orchestrator.md", "review.md"]
SKILLS = ["build-policy", "external-agents", "grill-with-docs", "handoff", "local-model", "orchestrator"]
WITH_UPSTREAM_TEXT = ["grill-with-docs", "handoff"]
VENDOR_SKILLS = {p.name for p in VENDOR.iterdir() if p.is_dir()}

INSTRUCTIONS = [*(ROOT / "rules" / r for r in RULES), *sorted(f for s in SKILLS for f in (OWN / s).rglob("*.md"))]
ALL_TEXTS = [*INSTRUCTIONS, OWN / "README.md", *sorted(f for s in SKILLS for f in (OWN / s).rglob("*.yaml"))]

# Commands the text uses that a later PR adds to bin/. Delete an entry when its file arrives.
PENDING = {"ext-agent", "heavy-slot", "orch-claude"}

# Commands from outside this repo.
EXTERNAL = {"awk", "claude", "coderabbit", "codex", "date", "gh", "git", "llama-server", "pbcopy",
            "realpath", "sleep", "sort"}
# Lower-case code that is a value or a tool name, not a command.
WORDS = {"architect", "before", "bughunt", "computer", "default", "denied", "error", "find", "general-purpose",
         "loading", "main", "navigate", "neon-xhigh", "opus", "other", "qa", "ready", "research", "review", "stopped",
         "thinking", "worktree", "xhigh"}
OTHER_FLAGS = {"--permission-mode", "--use-credits"}  # claude, coderabbit

# Places under the home folder that the tools create or the user fills in.
HOME_PLACES = re.compile(
    r"~/(?:\.config/orchestrator/(?:repos\.json)?"
    r"|\.local/state/orchestrator/(?:ledger\.json|handoffs/)"
    r"|\.claude/(?:handoff(?:/<repo>)?|ext-agents/(?:usage\.log|gemini-web-usage\.txt)?))")
# Relative paths that exist in the user's repos or at run time, not here.
RUNTIME_PATHS = {"GLOSSARY-MAP.md", "LATEST.md", "docs/adr/NNNN-slug.md", "experiments/", "handoff/LATEST.md",
                 "repos.json", "usage.log"}

NAME = re.search(r"^Copyright \(c\) \d+ (.+)$", (ROOT / "LICENSE").read_text(encoding="utf-8"), re.M)[1]
PERSONAL = {
    "owner's name": re.compile("|".join(re.escape(word) for word in NAME.split()), re.I),
    "home path": re.compile(r"/(?:Users|home)/\w|[A-Za-z]:\\+Users\\"),
    "e-mail address": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
}
FAMILY = r"(?:claude|opus|sonnet|haiku|fable|gemini|neon|helium|flash|pro|gpt|codex|composer|qwen|llama)"
VERSION = re.compile(
    rf"(?<![a-z]){FAMILY}[\s_-]?v?\d[\w.]*|\d+\.\d+[\s_-]{FAMILY}(?![a-z])|(?<![\w.])\d+b(?!\w)", re.I)
SHELL_BLOCKS = {"", "bash", "console", "sh", "shell", "zsh"}


def orch_parser() -> argparse.ArgumentParser:
    """The parser that bin/orch itself builds."""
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
    return built.value.args[0]


def ask_local_options() -> set[str]:
    """What main() and _main() in bin/ask-local compare the arguments with. Other flags in that file are llama-server's."""
    tree = ast.parse((BIN / "ask-local").read_text(encoding="utf-8"))
    mains = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ("main", "_main")]
    compared = [n for m in mains for n in ast.walk(m) if isinstance(n, ast.Compare) and ast.unparse(n.left).startswith("argv[")]
    found = {c.value for n in compared for side in n.comparators for c in ast.walk(side) if isinstance(c, ast.Constant)}
    return {f for f in found if isinstance(f, str) and f.startswith("-")} - {"--idle-watch"}  # internal


ORCH = orch_parser()
ORCH_COMMANDS = next(a for a in ORCH._actions if isinstance(a, argparse._SubParsersAction)).choices
ORCH_FLAGS = {flag for sub in ORCH_COMMANDS.values() for flag in sub._option_string_actions}
ASK_LOCAL = ask_local_options()


def code(text: str) -> list[str]:
    """Code spans, plus the lines of shell blocks with continued lines joined."""
    found = []
    for token in MARKDOWN.parse(text):
        if token.type == "inline":
            found += [t.content for t in token.children if t.type == "code_inline"]
        elif token.type == "fence" and token.info.strip() in SHELL_BLOCKS or token.type == "code_block":
            found += re.sub(r"\\\n", " ", token.content).splitlines()
    return found


def commands(line: str) -> list[list[str]]:
    """The commands in a line, as words. <placeholders> become 1, and [optional parts] count as given."""
    line = re.sub(r"<[a-zA-Z][^<>]*>", "1", line.removeprefix("! "))
    line = re.sub(r"\[(-[^\[\]]*)\]", r"\1", line)
    lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        words = list(lexer)
    except ValueError:  # an unclosed quote: not a command line
        words = line.split()
    found = [[]]
    for word in words:
        if re.fullmatch(r"[|&;()]+", word):
            found.append([])
        elif found[-1] or not re.match(r"\w+=", word):  # skip VAR=value in front
            found[-1].append(word)
    return [words for words in found if words]


def personal_problems(text: str) -> list[str]:
    return [label for label, pattern in PERSONAL.items() if pattern.search(text)]


def version_problems(text: str) -> list[str]:
    return [f"model version: {m[0]}" for m in VERSION.finditer(text)]


def sections(file: Path) -> list[str]:
    return re.findall(r"^## (\d+)\.", file.read_text(encoding="utf-8"), re.M) if file.is_file() else []


def anchors(file: Path) -> set[str]:
    headings = re.findall(r"^#+ (.+)$", file.read_text(encoding="utf-8"), re.M)
    return {re.sub(r"[^\w -]", "", h).strip().lower().replace(" ", "-") for h in headings}


def link_problems(text: str, page: Path) -> list[str]:
    problems = []
    for link, anchor in re.findall(r"\]\(([^)\s#]*)(?:#([^)\s]+))?\)", text):
        target = page.parent / link if link else page
        if re.match(r"[a-z]+:", link) or link.startswith("../../issues/"):  # GitHub resolves that one
            continue
        if not target.exists():
            problems.append(f"broken link: {link}")
        elif anchor and anchor not in anchors(target):
            problems.append(f"no such heading: {link}#{anchor}")
    return problems


def path_problems(text: str, page: Path = ROOT / "README.md") -> list[str]:
    problems = link_problems(text, page)
    for path in re.findall(r"~/[\w./<>-]*", text):
        path = path.rstrip(".")
        skill = re.fullmatch(r"~/\.claude/skills/([^/]+)/?(.*)", path)
        if skill:
            ok = skill[1] == "<name>" or any((base / skill[1] / skill[2]).exists() for base in (OWN, VENDOR))
        else:
            ok = HOME_PLACES.fullmatch(path)
        if not ok:
            problems.append(f"no such place: {path}")
    for span in code(text):
        if re.fullmatch(r"\w[\w.-]*(?:/[\w.-]+)*(?:/|\.(?:md|json|yaml|py|log|txt))", span):
            if span not in RUNTIME_PATHS and not any((base / span).exists() for base in (ROOT, page.parent)):
                problems.append(f"no such file: {span}")
    for name in re.findall(r"(?<![\w/~.-])(?:\./)?bin/([\w-]+)", text):
        if not (BIN / name).is_file() and name not in PENDING:
            problems.append(f"no such file: bin/{name}")
    for number in re.findall(r"\bADRs? (\d{4})", text):
        if not list((ROOT / "docs" / "adr").glob(f"{number}-*.md")):
            problems.append(f"no such ADR: {number}")
    for named, number in re.findall(r"(build-policy`? |runbook,? )?§(\d+)", text):
        skill = {"b": "build-policy", "r": "orchestrator"}.get(named[:1])
        if number not in sections(OWN / skill / "SKILL.md" if skill else page):
            problems.append(f"no such section: {named}§{number}")
    return problems


def command_problems(text: str) -> list[str]:
    problems = []
    skills = {*SKILLS, *VENDOR_SKILLS}
    for name, *rest in (words for span in code(text) for words in commands(span)):
        if re.fullmatch(r"/[a-z][\w-]*", name) and name[1:] not in skills:
            problems.append(f"no such slash command: {name}")
        elif re.fullmatch(r"--[a-z][\w-]*", name) and name not in ORCH_FLAGS | ASK_LOCAL | OTHER_FLAGS:
            problems.append(f"unknown flag: {name}")
        elif re.fullmatch(r"[a-z][a-z0-9-]*", name):
            if name not in {*skills, *PENDING, *EXTERNAL, *WORDS} and not (BIN / name).is_file():
                problems.append(f"unknown skill or command: {name}")
        if name == "ask-local":
            problems += [f"ask-local has no {w}" for w in rest if re.match(r"--?[a-z]", w) and w not in ASK_LOCAL]
    return problems


def orch_problems(text: str) -> list[str]:
    # Prose too: write `orch` in backticks when a word that is not a subcommand follows.
    problems = [f"no such orch subcommand: {name}"
                for name in re.findall(r"(?<![\w/.-])orch[ \t]+([a-z][\w-]*)", text) if name not in ORCH_COMMANDS]
    for name, *rest in (words for span in code(text) for words in commands(span)):
        # A subcommand alone, like `orch resume`, is a name. With arguments it must be a call that works.
        if name in ("orch", "bin/orch") and len(rest) > 1 and rest[0] in ORCH_COMMANDS:
            try:
                ORCH.parse_args(rest)
            except SystemExit:
                problems.append(f"orch rejects: {' '.join(rest)}")
    return problems


def label(path: Path) -> str:
    return str(path.relative_to(ROOT))


def test_every_rule_file_and_skill_is_here_and_no_other():
    assert sorted(p.name for p in (ROOT / "rules").glob("*.md")) == RULES
    assert sorted(p.name for p in OWN.iterdir() if p.is_dir() and p != VENDOR) == SKILLS


@pytest.mark.parametrize("skill", SKILLS)
def test_skill_has_matching_name_and_a_description(skill):
    block = re.match(r"---\n(.*?\n)---\n", (OWN / skill / "SKILL.md").read_text(encoding="utf-8"), re.S)
    assert block, "no frontmatter"
    valid, meta = parse_yaml(block[1])
    assert valid, "not valid YAML"
    assert meta["name"] == skill
    assert meta["description"].strip()


@pytest.mark.parametrize("skill", WITH_UPSTREAM_TEXT)
def test_folder_with_upstream_text_carries_its_licence(skill):
    assert hashlib.sha256((OWN / skill / MP).read_bytes()).hexdigest() == LICENCES[MP]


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
    assert path_problems(text, path) + command_problems(text) + orch_problems(text) == []


@pytest.mark.parametrize("page", [ROOT / "README.md", OWN / "README.md"], ids=label)
def test_readme_links_work(page):
    assert link_problems(page.read_text(encoding="utf-8"), page) == []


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
    (path_problems, "see [this](LICENSE#no-such-heading)"),
    (path_problems, "run bin/no-such-tool"),
    (path_problems, "why: ADR 9999"),
    (path_problems, "see `build-policy` §9"),
    (path_problems, "see the runbook, §9"),
    (path_problems, "a section of a page that has none: §1"),
    (command_problems, "load the `no-such-skill` skill"),
    (command_problems, "type `/no-such-skill`"),
    (command_problems, "run `no-such-command --now`"),
    (command_problems, "type `/no-such-skill with arguments`"),
    (command_problems, "```bash\nno-such-command\n```"),
    (command_problems, "```sh\nno-such-command\n```"),
    (command_problems, "```zsh\nno-such-command\n```"),
    (command_problems, "```\nno-such-command\n```"),
    (command_problems, "run `git status && no-such-command`"),
    (command_problems, "pass `--no-such-flag`"),
    (command_problems, "run `ask-local --no-such-flag`"),
    (command_problems, "run `ask-local --port 1`"),  # a llama-server flag in the same file
    (orch_problems, "run `orch frobnicate`"),
    (orch_problems, "run orch frobnicate"),
    (orch_problems, "run `orch spawn <repo> <slug> --no-such-flag`"),
    (orch_problems, "run `orch diff <task-id> --force-fresh`"),
    (orch_problems, "run `git status && orch diff <task-id> --no-such-flag`"),
    (orch_problems, "run `orch resume <task-id> --feedback`"),
    (orch_problems, "run `orch spawn <repo> <slug>`"),
    (orch_problems, "run `orch review <task-id> --reviewer claude`"),
    (orch_problems, "```bash\norch spawn a b \\\n  --no-such-flag\n```"),
])
def test_checks_catch_a_planted_problem(check, planted):
    assert check(planted)


@pytest.mark.parametrize("check, fine", [
    (version_problems, "an Opus worker, then Codex at `xhigh`, within 300k tokens"),
    (path_problems, "Read `~/.claude/skills/domain-modeling/ADR-FORMAT.md` and `docs/harness-backlog.md` (ADR 0018, build-policy §2)"),
    (command_problems, "the `tdd` skill, `orch status`, `ask-local --status` and `ext-agent codex -j qa`"),
    (command_problems, "```js\nconst b = 1\n```"),
    (orch_problems, "`orch` hands it on; run `orch diff <task-id> --full`, then `orch resume`"),
    (orch_problems, "```sh\norch spawn <repo> <slug> \\\n  --brief \"a; b\" \\\n  [--issue <N>]\n```"),
])
def test_checks_accept_good_text(check, fine):
    assert check(fine) == []
