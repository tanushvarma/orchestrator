"""tools/leak-check against real temporary git repos.

Anything that looks like a leak is built from pieces at run time: this file must pass the check too.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "leak-check"
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ENV.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
           GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.test",
           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.test")

NAME = "zel" + "da"
MAC, LINUX, WINDOWS = "/Users/" + NAME, "/home/" + NAME, "C:\\Users\\" + NAME
TRAILER = "Co-Authored-" + "By: "
FOOTER = "Generated " + "with "
AI_ADDR = " <noreply@" + "anthropic.com>"
A = "aB3" * 30  # filler for token bodies


class Repo:
    def __init__(self, path):
        self.path = path
        path.mkdir()
        self.git("init", "-q", "-b", "main")
        self.base = self.commit("init")

    def git(self, *args, **kw):
        return subprocess.run(["git", *args], cwd=self.path, env=ENV, check=True, capture_output=True, **kw).stdout

    def write(self, name, data):
        (self.path / name).write_bytes(data if isinstance(data, bytes) else data.encode())
        self.git("add", "-A")

    def commit(self, message):
        self.git("commit", "-q", "--allow-empty", "--cleanup=verbatim", "-F", "-", input=message.encode())
        return self.git("rev-parse", "HEAD").decode().strip()

    def check(self, *args, cwd=None):
        r = subprocess.run([sys.executable, str(TOOL), *args], cwd=cwd or self.path, env=ENV,
                           capture_output=True, text=True, timeout=60)
        assert NAME not in r.stdout + r.stderr and "Traceback" not in r.stderr
        return r.returncode, r.stdout.splitlines()

    def check_line(self, line, *args):
        """Findings for one line of a tracked file."""
        self.write("f.txt", f"first\n{line}\nlast\n")
        code, out = self.check(*args)
        assert code == (1 if out else 0)
        assert all(o.startswith("f.txt:2: ") for o in out), out
        return [o.removeprefix("f.txt:2: ") for o in out]

    def check_message(self, message):
        """Findings for one commit message."""
        sha = self.commit(message)
        code, out = self.check("--base", "HEAD~1")
        assert code == (1 if out else 0)
        assert all(o.startswith(f"commit {sha}: ") for o in out), out
        return [o.removeprefix(f"commit {sha}: ") for o in out]


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path / "repo")


# ------------------------------------------------------------------ home paths
@pytest.mark.parametrize("line", [
    MAC + "/x", MAC, LINUX + "/x", f'"{LINUX}"', WINDOWS, WINDOWS + "\\x", WINDOWS.replace("\\", "\\\\"),
    "file://" + MAC, "see `" + LINUX + "`.", r'{"out": "a\n' + LINUX + '/x"}', "/Users/u" + NAME, "/Users/<" + NAME + ">/x",
])
def test_home_path_is_found(repo, line):
    assert repo.check_line(line) == ["home-path"]


@pytest.mark.parametrize("line", [
    *(f"{root}{name}{end}" for root in ("/Users/", "/home/", "C:\\Users\\")
      for name in ("u", "user", "you", "your-user", "runner", "example", "...", "<name>") for end in ("", "/x")),
    "It lives in /home/you.", "/Users/$USER/x", "/Users/, /tmp/", "~/x", "src/home/page.ts", "https://example.test/home/page",
])
def test_made_up_home_path_passes(repo, line):
    assert repo.check_line(line) == []


# ------------------------------------------------------------------------ keys
KEYS = {
    "pem": ("private-key", "-----BEGIN " + "PRIVATE KEY-----"),
    "openssh": ("private-key", "-----BEGIN " + "OPENSSH PRIVATE KEY-----"),
    "pgp": ("private-key", "-----BEGIN " + "PGP PRIVATE KEY BLOCK-----"),
    **{f"github-{p}": ("github-token", f"{p}_" + A[:36]) for p in ("ghp", "gho", "ghu", "ghs", "ghr")},
    "github-stateless": ("github-token", "ghs_" + "12345_" + A[:30] + "." + A[:40] + "." + A[:40]),
    "github-fine": ("github-token", "github_" + "pat_" + A[:22] + "_" + A[:59]),
    "openai-old": ("openai-key", "sk-" + A[:48]),
    "openai-project": ("openai-key", "sk-" + "proj-" + A[:40] + "-_" + A[:40]),
    "openai-service": ("openai-key", "sk-" + "svcacct-" + A[:40]),
    "anthropic": ("anthropic-key", "sk-" + "ant-api03-" + A[:80] + "-AA"),
    "google": ("google-key", "AI" + "za" + A[:35]),
    "google-new": ("google-key", "AQ" + ".Ab" + A[:45]),
    "google-oauth": ("google-key", "GOC" + "SPX-" + A[:28]),
    "aws-id": ("aws-key", "AK" + "IA" + "ABCD2345" * 2),
    "aws-session-id": ("aws-key", "AS" + "IA" + "ABCD2345" * 2),
    "aws-secret": ("aws-key", "aws_secret_" + "access_key = " + A[:40]),
    "slack-bot": ("slack-token", "xo" + "xb-123456789012-" + A[:24]),
    "slack-app": ("slack-token", "xa" + "pp-1-A0123-" + A[:24]),
    "slack-hook": ("slack-token", "https://hooks.slack" + ".com/services/T0123/B0123/" + A[:24]),
    "huggingface": ("huggingface-token", "h" + "f_" + A[:34]),
}


@pytest.mark.parametrize("rule, key", KEYS.values(), ids=KEYS)
def test_key_is_found_and_never_printed(repo, rule, key):
    for line in (key, f'KEY="{key}"', r'{"log": "a\n' + key + '"}'):
        assert repo.check_line(line) == [rule]  # exact, so nothing of the key is in the output


@pytest.mark.parametrize("line", [
    "sk-", "ghp_...", "bin/ask-local --to-chat", "task-" + A[:40], "sk-learn", "hf_hub_download", "AKIA", "xoxb-...",
    "-----BEGIN PUBLIC KEY-----", "-----BEGIN CERTIFICATE-----", "set aws_secret_access_key in your shell", A,
])
def test_text_near_a_key_passes(repo, line):
    assert repo.check_line(line) == []


# ----------------------------------------------------------------- attribution
AI_TRAILERS = [TRAILER + who for who in (
    "Claude" + AI_ADDR, "Claude Opus 5" + AI_ADDR, "Claude Code <x@example.test>", "Someone" + AI_ADDR,
    "ChatGPT <x@example.test>", "Codex <x@example.test>", "Cursor Agent <x@example.test>", "Gemini <x@example.test>",
    "Copilot <1+Copilot@users.noreply.github.com>", "x <1+devin-ai-integration[bot]@users.noreply.github.com>")]
AI_FOOTERS = [FOOTER + "Claude Code", "🤖 " + FOOTER + "[Claude Code](https://example.test/x)", FOOTER + "Codex"]
HUMAN = [TRAILER + who for who in (
    "Ada Lovelace <ada@example.test>", "Claude Dupont <claude@example.test>", "Devin Smith <devin@example.test>",
    "Bob <bob@openai.com>", "Ada <1+ada@users.noreply.github.com>", "Claudette <1+claudette@users.noreply.github.com>")]
FORBIDDING = [
    "Omit AI names and Co-Authored-By trailers.",
    "- Never add `" + TRAILER + "Claude" + AI_ADDR + "`.",
    TRAILER + "Claude" + AI_ADDR + " is not allowed.",
    TRAILER + "lines that name Claude are not allowed.",
    FOOTER + "Claude Code footers are not allowed.",
    "Remove '" + FOOTER + "Claude Code'.",
    FOOTER + "a script",
]


@pytest.mark.parametrize("line", AI_TRAILERS + AI_FOOTERS)
def test_ai_attribution_is_found(repo, line):
    assert repo.check_message(f"Add x\n\n{line}\n") == ["ai-attribution"]
    assert repo.check_message(f"Add x\n\n{line.lower()}\n") == ["ai-attribution"]
    assert repo.check_line(line) == ["ai-attribution"]


@pytest.mark.parametrize("line", HUMAN + [f for f in FORBIDDING if not f.startswith((TRAILER + "Claude", FOOTER + "C"))])
def test_human_co_author_and_rule_text_pass_in_a_message(repo, line):
    assert repo.check_message(f"Add x\n\n{line}\n") == []


@pytest.mark.parametrize("line", HUMAN + FORBIDDING)
def test_human_co_author_and_rule_text_pass_in_a_file(repo, line):
    assert repo.check_line(line) == []


# --------------------------------------------------------------- private terms
@pytest.fixture
def terms(tmp_path):
    f = tmp_path / "terms.txt"
    f.write_bytes("\ufeffzorbco\n\n# quux\n  Blue  Falcon \n".encode())  # with a BOM, as some editors save it
    return str(f)


@pytest.mark.parametrize("line, hit", [
    ("the ZorbCo deal", True), ("zorbco_client", True), ("x/zorbco.py", True), (r'"a\nzorbco"', True), ("blue falcon", True),
    ("zorbcorp", False), ("azorbco", False), ("zorbco2", False), ("blue falcons", False), ("blue", False), ("quux", False),
])
def test_private_terms(repo, terms, line, hit):
    assert repo.check_line(line, "--terms", terms) == (["private-term"] if hit else [])
    assert repo.check_line(line) == []


def test_a_leak_in_a_file_name_is_found_and_masked(repo, terms):
    repo.write("zorbco-plan.md", "zorbco\n")
    sha = repo.commit("add a file")
    found = ["***-plan.md:0: private-term", "***-plan.md:1: private-term"]
    assert repo.check("--terms", terms, "--base", repo.base) == (1, found + [f"commit {sha}: {f}" for f in found])


@pytest.mark.parametrize("content", [None, b"", b"\n# only a comment\n", b"\xff\xfe\n"])
def test_missing_or_empty_terms_file_is_an_error(repo, tmp_path, content):
    f = tmp_path / "bad.txt"
    if content is not None:
        f.write_bytes(content)
    assert repo.check("--terms", str(f)) == (2, [])
    assert repo.check("--terms", "") == (2, [])


# --------------------------------------------------------------------- history
def test_a_leak_added_then_removed_is_found_with_base(repo):
    repo.write("f.txt", f"ok\n{MAC}/x\n")
    sha = repo.commit("add")
    repo.write("f.txt", "ok\n")
    repo.commit("remove")
    assert repo.check() == (0, [])
    assert repo.check("--base", repo.base) == (1, [f"commit {sha}: f.txt:2: home-path"])
    assert repo.check("--base", sha) == (0, [])  # removing a line is not a new leak


def test_a_later_commit_is_not_blamed_for_an_older_line(repo):
    repo.write("f.txt", MAC)
    old = repo.commit("add")
    repo.write("f.txt", f"new first line\n{MAC}")
    repo.commit("edit")
    assert repo.check("--base", old) == (1, ["f.txt:2: home-path"])  # from the file scan only


def test_config_and_attributes_cannot_hide_a_leak(repo):
    for key, value in (("color.ui", "always"), ("diff.noprefix", "true"), ("diff.external", "true"),
                       ("log.showSignature", "true"), ("core.quotePath", "false"), ("i18n.logOutputEncoding", "utf-16")):
        repo.git("config", key, value)
    repo.write(".gitattributes", "* -diff -text binary\n")
    repo.write("f.txt", MAC)
    sha = repo.commit(f"add\n\n{LINUX}")
    repo.write("f.txt", "")
    repo.commit("remove")
    assert repo.check("--base", "main~2") == (1, [f"commit {sha}: home-path", f"commit {sha}: f.txt:1: home-path"])


def test_a_leak_added_by_the_merge_commit_itself(repo):
    repo.git("checkout", "-q", "-b", "side")
    repo.write("f.txt", "side\n")
    repo.commit("side")
    repo.git("checkout", "-q", "main")
    repo.write("g.txt", "main\n")
    repo.commit("main")
    repo.git("merge", "-q", "--no-commit", "side")
    repo.write("f.txt", f"side\n{MAC}\n")
    sha = repo.commit("merge")
    repo.write("f.txt", "side\n")
    repo.commit("remove")
    assert repo.check("--base", repo.base) == (1, [f"commit {sha}: f.txt:2: home-path"])


# ------------------------------------------------------------ errors and files
@pytest.mark.parametrize("args", [["--base", "nope"], ["--base", "0" * 40], ["--base", ""], ["--base=--all"],
                                  ["--base"], ["--bas", "HEAD"], ["extra"]])
def test_bad_usage_is_an_error(repo, args):
    assert repo.check(*args) == (2, [])


def test_not_a_repo_is_an_error(repo, tmp_path):
    assert repo.check(cwd=tmp_path) == (2, [])


def test_shallow_clone_with_base_is_an_error(repo, tmp_path):
    repo.commit("second")
    repo.git("clone", "-q", "--depth", "1", repo.path.as_uri(), str(tmp_path / "shallow"))
    assert repo.check("--base", "HEAD", cwd=tmp_path / "shallow") == (2, [])


def test_unreadable_tracked_file_is_an_error(repo):
    repo.write("f.txt", "ok")
    (repo.path / "f.txt").unlink()
    assert repo.check() == (2, [])


def test_odd_file_names_stay_on_one_line(repo):
    repo.write("a b.txt", MAC)
    repo.write("::error::x\ny.txt", MAC)
    sha = repo.commit("add")
    found = [r'"::error::x\ny.txt":1: home-path', "a b.txt:1: home-path"]
    assert repo.check("--base", repo.base) == (1, found + [f"commit {sha}: {f}" for f in found])


def test_binary_file_is_skipped(repo):
    repo.write("f.bin", b"\0\1" + MAC.encode())
    repo.commit("add")
    assert repo.check("--base", repo.base) == (0, [])


def test_symlink_target_is_scanned_and_not_followed(repo, tmp_path):
    (tmp_path / "outside").write_text(MAC)
    (repo.path / "ok").symlink_to("../outside")
    (repo.path / "bad").symlink_to(MAC + "/x")  # dangling
    repo.git("add", "-A")
    assert repo.check() == (1, ["bad:1: home-path"])


def test_whole_repo_is_scanned_from_a_subfolder_and_untracked_files_are_not(repo):
    repo.write("f.txt", MAC)
    (repo.path / "sub").mkdir()
    (repo.path / "untracked.txt").write_text(MAC)
    assert repo.check(cwd=repo.path / "sub") == (1, ["f.txt:1: home-path"])


def test_this_repo_passes(repo):
    assert TOOL.stat().st_mode & 0o111
    assert repo.check(cwd=ROOT) == (0, [])
