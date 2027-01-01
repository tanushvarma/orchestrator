"""tools/leak-check against real temporary git repos.

Anything that looks like a leak is built from pieces at run time: this file must pass the check too.
"""
import os
import re
import subprocess
import sys
import time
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
        self.secrets = [NAME]  # must never show up in any output
        self.git("init", "-q", "-b", "main")
        self.write("README", "ok\n")
        self.base = self.commit("init")

    def git(self, *args, **kw):
        return subprocess.run(["git", *args], cwd=self.path, env=ENV, check=True, capture_output=True, **kw).stdout

    def write(self, name, data):
        (self.path / name).parent.mkdir(parents=True, exist_ok=True)
        (self.path / name).write_bytes(data if isinstance(data, bytes) else data.encode())
        self.git("add", "-A")

    def commit(self, message, *config):
        self.git(*config, "commit", "-q", "--allow-empty", "--cleanup=verbatim", "-F", "-", input=message.encode())
        return self.git("rev-parse", "HEAD").decode().strip()

    def run(self, *cmd, cwd=None, **env):
        r = subprocess.run(cmd, cwd=cwd or self.path, env={**ENV, **env}, capture_output=True, text=True, timeout=60)
        assert "Traceback" not in r.stderr
        for secret in self.secrets:
            assert secret.lower() not in r.stdout.lower()
            assert secret.lower() not in r.stderr.lower()
        return r

    def check(self, *args, **kw):
        r = self.run(sys.executable, str(TOOL), *args, **kw)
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
    "~/.claude/projects/-Users-" + NAME + "-Workspace-x", "-Users-" + NAME, "projects/-home-" + NAME + "-x",
    "cc -I" + LINUX + "/include", "cc -L" + LINUX + "/lib", "ssh://host" + LINUX, "ssh://me@host:22" + LINUX + "/x",
    "vscode-remote://ssh-remote+host" + LINUX, "/var" + LINUX, "ssh://host/var" + LINUX,
    "C:/users/" + NAME, "c:\\users\\" + NAME, r'"a\nC:/Users/' + NAME + '"', "/Users/Shared-" + NAME,
])
def test_home_path_is_found(repo, line):
    assert repo.check_line(line) == ["home-path"]


@pytest.mark.parametrize("line", [
    *(f"{root}{name}{end}" for root in ("/Users/", "/home/", "C:\\Users\\")
      for name in ("u", "user", "you", "your-user", "runner", "example", "...", "<name>") for end in ("", "/x")),
    *(f"{root}{name}/x" for root in ("/Users/", "/home/") for name in (
        "Shared", "linuxbrew", "ubuntu", "node", "<user>", "<you>", "<username>", "username", "USERNAME", "me")),
    "~/.claude/projects/-Users-you-Workspace", "-Users-your-user-x", "All-Users-Guide", 'href="/home/settings"',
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
    "gitlab": ("gitlab-token", "gl" + "pat-" + A[:20]),
    "stripe": ("stripe-key", "sk_" + "live_" + A[:24]),
    "stripe-restricted": ("stripe-key", "rk_" + "live_" + A[:24]),
    "npm": ("npm-token", "np" + "m_" + A[:36]),
    "pypi": ("pypi-token", "py" + "pi-" + "AgEIcHlwaS5vcmc" + A[:60]),
    "openrouter": ("openrouter-key", "sk-" + "or-v1-" + "0a1b" * 16),
    "kaggle": ("kaggle-token", "KG" + "AT_" + "0a1b" * 8),
    "google-access": ("google-key", "ya" + "29." + A[:60]),
    "aws-json": ("aws-key", '"Secret' + 'AccessKey": "' + A[:40] + '"'),
    "aws-configure": ("aws-key", "aws configure set aws_secret_" + "access_key " + A[:40]),
    "huggingface": ("huggingface-token", "h" + "f_" + A[:34]),
}


@pytest.mark.parametrize("rule, key", KEYS.values(), ids=KEYS)
def test_key_is_found_and_never_printed(repo, rule, key):
    repo.secrets += [key, A[:16]]
    for line in (key, f'KEY="{key}"', r'{"log": "a\n' + key + '"}'):
        assert repo.check_line(line) == [rule]  # exact, so nothing of the key is in the output


@pytest.mark.parametrize("line", [
    "sk-", "ghp_...", "bin/ask-local --to-chat", "task-" + A[:40], "sk-learn", "hf_hub_download", "AKIA", "xoxb-...",
    "-----BEGIN PUBLIC KEY-----", "-----BEGIN CERTIFICATE-----", "set aws_secret_access_key in your shell", A,
    "npm_config_cache", "pypi-publish", "sk_live_...", "glpat-...", '"SecretAccessKey": "..."',
])
def test_text_near_a_key_passes(repo, line):
    assert repo.check_line(line) == []


# ----------------------------------------------------------------- attribution
AI_TRAILERS = [TRAILER + who for who in (
    "Claude" + AI_ADDR, "Claude Opus 5" + AI_ADDR, "Claude Code <x@example.test>", "Someone" + AI_ADDR,
    "ChatGPT <x@example.test>", "Codex <x@example.test>", "Cursor Agent <x@example.test>", "Gemini <x@example.test>",
    "Copilot <1+Copilot@users.noreply.github.com>", "x <1+devin-ai-integration[bot]@users.noreply.github.com>",
    "GPT-4o <x@example.test>", "claude-3-5-sonnet <x@example.test>", "google-labs-jules[bot] <x@example.test>",
    "x <1+google-labs-jules[bot]@users.noreply.github.com>")]
AI_FOOTERS = [FOOTER + "Claude Code", "🤖 " + FOOTER + "[Claude Code](https://example.test/x)", FOOTER + "Codex",
              FOOTER + "Claude Opus 5.6.", FOOTER + "GPT-4o", "🤖 " + FOOTER + "[Claude Code](https://example.test/x) 🤖"]
HUMAN = [TRAILER + who for who in (
    "Ada Lovelace <ada@example.test>", "Claude Dupont <claude@example.test>", "Devin Smith <devin@example.test>",
    "Bob <bob@openai.com>", "Jules Verne <jules@example.test>", "Jean Claude <jc@example.test>", "Ada <1+ada@users.noreply.github.com>", "Claudette <1+claudette@users.noreply.github.com>")]
FORBIDDING = [
    "Omit AI names and Co-Authored-By trailers.",
    "- Never add `" + TRAILER + "Claude" + AI_ADDR + "`.",
    TRAILER + "Claude" + AI_ADDR + " is not allowed.",
    TRAILER + "lines that name Claude are not allowed.",
    FOOTER + "Claude Code footers are not allowed.",
    "Remove '" + FOOTER + "Claude Code'.",
    FOOTER + "a script",
    FOOTER + "openai-python from the schema",
    FOOTER + "Codex by hand-written rules",
]


@pytest.mark.parametrize("line", AI_TRAILERS + AI_FOOTERS)
def test_ai_attribution_is_found(repo, line):
    assert repo.check_message(f"Add x\n\n{line}\n") == ["ai-attribution"]
    assert repo.check_message(f"Add x\n\n{line.lower()}\n") == ["ai-attribution"]
    assert repo.check_line(line) == ["ai-attribution"]


@pytest.mark.parametrize("line", HUMAN + [f for f in FORBIDDING if not f.startswith(TRAILER + "Claude")])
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
    ("blue-falcon", True), ("blue_falcon", True), ("BlueFalcon", True), ("BLUE__FALCON_ID", True),
    ("zorbcorp", False), ("azorbco", False), ("zorbco2", False), ("blue falcons", False), ("blue", False), ("quux", False),
])
def test_private_terms(repo, terms, line, hit):
    repo.secrets += ["zorbco", "falcon"]
    assert repo.check_line(line, "--terms", terms) == (["private-term"] if hit else [])
    assert repo.check_line(line) == []


def test_a_term_written_with_a_separator_matches_the_other_spellings(repo, tmp_path):
    (tmp_path / "t").write_text("blue-falcon\n")
    assert repo.check_line("Blue Falcon", "--terms", str(tmp_path / "t")) == ["private-term"]


@pytest.mark.parametrize("listed, name, shown", [
    ("acme\nacme north\nnorth pole", "x acme north pole y", "x *** y"),  # overlapping
    ("north\nacme north pole", "acme-north-pole.md", "***.md"),  # nested
    ("pole\nnorth pole\nacme north", "acme_north_pole", "***"),
    ("pole acme pole", "pole acme pole acme pole", "***"),  # overlaps itself
])
def test_overlapping_terms_are_masked_as_one(repo, tmp_path, listed, name, shown):
    repo.secrets += ["acme", "north", "pole"]
    (tmp_path / "t").write_text(listed)
    repo.write(name, "ok")
    assert repo.check("--terms", str(tmp_path / "t")) == (1, [f"{shown}:0: private-term"])


@pytest.mark.parametrize("rule, name, shown", [
    ("home-path", "x" + MAC + "/y", "x***/y"), ("home-path", "-Users-" + NAME + "-x.md", "***-x.md"),
    *((*KEYS[k], "***") for k in ("github-ghp", "anthropic", "npm", "aws-id", "pem")),
])
def test_a_key_or_home_path_in_a_file_name_is_masked(repo, rule, name, shown):
    repo.secrets.append(name)
    repo.write(name, "ok")
    sha = repo.commit("add")
    found = f"{shown}:0: {rule}"
    assert repo.check("--base", repo.base) == (1, [found, f"commit {sha}: {found}"])


def test_a_term_in_a_file_name_is_found_and_masked(repo, terms):
    repo.secrets.append("zorbco")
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


@pytest.mark.parametrize("who", ["author", "committer"])
@pytest.mark.parametrize("name, email, rule", [
    ("Claude", "x@example.test", "ai-attribution"), ("x", AI_ADDR.strip(" <>"), "ai-attribution"),
    ("Zorbco Bot", "x@example.test", "private-term"), ("x", "x@zorbco.test", "private-term"),
    ("Claude Dupont", "claude@example.test", None),
])
def test_commit_identity_is_scanned(repo, terms, who, name, email, rule):
    repo.secrets.append("zorbco")
    env = {**ENV, f"GIT_{who.upper()}_NAME": name, f"GIT_{who.upper()}_EMAIL": email}
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "x"], cwd=repo.path, env=env, check=True)
    sha = repo.git("rev-parse", "HEAD").decode().strip()
    expected = [f"commit {sha}: {rule}"] if rule else []
    assert repo.check("--base", repo.base, "--terms", terms) == (len(expected), expected)


def test_all_scans_every_commit_including_the_first(tmp_path):
    repo = Repo(tmp_path / "r")
    repo.git("checkout", "-q", "--orphan", "fresh")
    repo.write("f.txt", MAC)
    first = repo.commit("root")
    repo.write("f.txt", "ok")
    repo.commit(f"remove\n\n{MAC}")
    last = repo.git("rev-parse", "HEAD").decode().strip()
    assert repo.check("--all") == (1, [f"commit {first}: f.txt:1: home-path", f"commit {last}: home-path"])
    assert repo.check("--all", "--base", first) == (2, [])


@pytest.mark.parametrize("before, commits", [("0" * 40, 2), ("1" * 40, 2), ("", 2), ("HEAD", 0), ("HEAD~1", 1)])
def test_ci_step_scans_all_history_when_before_is_unusable(repo, before, commits):
    step = re.search(r"^        run: \|\n((?:          .*\n|\n)+)", (ROOT / ".github/workflows/ci.yml").read_text(), re.M)[1]
    repo.commit(MAC)
    repo.commit(MAC)
    (repo.path / "tools").mkdir()
    (repo.path / "tools" / "leak-check").symlink_to(TOOL)
    path = f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"
    if before.startswith("HEAD"):
        before = repo.git("rev-parse", before).decode().strip()
    r = repo.run("bash", "-e", "-c", re.sub(r"^ {10}", "", step, flags=re.M), BASE=before, PATH=path)
    assert r.returncode == (1 if commits else 0), r.stderr
    assert len([line for line in r.stdout.splitlines() if line.endswith(": home-path")]) == commits


def test_findings_are_printed_even_when_the_check_cannot_finish(repo):
    repo.write("a.txt", MAC)
    assert repo.check("--base", "nope") == (2, ["a.txt:1: home-path"])
    repo.write("b.txt", "ok")
    (repo.path / "b.txt").unlink()
    assert repo.check() == (2, ["a.txt:1: home-path"])


# ------------------------------------------------------------------- allowlist
ALLOW = ".leak-check-allow"


def test_allowlist_clears_one_rule_of_one_commit(repo):
    repo.write("f.txt", f"{MAC}\n{KEYS['npm'][1]}\n")
    sha = repo.commit("add")
    repo.write("f.txt", "ok")
    again = repo.commit(f"remove\n\n{MAC}")
    repo.write(ALLOW, f"# reviewed\n\n{sha} home-path  # a test machine\n")
    repo.commit("allow")
    code, out = repo.check("--base", repo.base)
    assert (code, out) == (1, [f"commit {sha}: f.txt:2: npm-token", f"commit {again}: home-path"])
    repo.write(ALLOW, f"{sha} home-path\n{sha} npm-token\n{again} home-path\n")
    r = repo.run(sys.executable, str(TOOL), "--base", repo.base)
    assert (r.returncode, r.stdout) == (0, "") and "3 allowed" in r.stderr


def test_allowlist_never_clears_a_current_file(repo):
    repo.write("f.txt", MAC)
    sha = repo.commit("add")
    repo.write(ALLOW, f"{sha} home-path\n")
    assert repo.check("--base", repo.base) == (1, ["f.txt:1: home-path"])


def test_untracked_allowlist_is_ignored(repo):
    sha = repo.commit(MAC)
    (repo.path / ALLOW).write_text(f"{sha} home-path\n")
    assert repo.check("--base", repo.base) == (1, [f"commit {sha}: home-path"])


@pytest.mark.parametrize("entry", ["abc123 home-path", "a" * 40, "a" * 40 + " no-such-rule", "a" * 40 + " *", "* home-path",
                                   "a" * 40 + " home-path extra"])
def test_malformed_allowlist_is_an_error(repo, entry):
    repo.write(ALLOW, entry + "\n")
    assert repo.check() == (2, [])


# ------------------------------------------------------------ errors and files
@pytest.mark.parametrize("var", ["GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"])
def test_git_redirect_variables_are_ignored(repo, tmp_path, var):
    repo.write("f.txt", MAC)
    assert repo.check(**{var: str(tmp_path / "nowhere")}) == (1, ["f.txt:1: home-path"])


def test_no_tracked_files_is_an_error(repo):
    repo.git("rm", "-q", "--cached", "README")
    assert repo.check() == (2, [])


def test_old_python_is_refused_with_a_reason(repo):
    code = "import runpy, sys; sys.version_info = (3, 9, 6); sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')"
    r = repo.run(sys.executable, "-c", code, str(TOOL))
    assert r.returncode == 2 and "Python 3.10" in r.stderr


@pytest.mark.skipif(not Path("/usr/bin/python3").exists(), reason="needs a system Python")
def test_system_python_runs_it_or_says_why_not(repo):
    r = repo.run("/usr/bin/python3", str(TOOL))  # 3.9 on macOS: the file must still parse
    assert r.returncode == 0 or (r.returncode == 2 and "Python 3.10" in r.stderr), r.stderr


@pytest.mark.parametrize("line", [
    FOOTER + "Claude" + "." * 200_000 + "x", FOOTER + "." * 200_000 + "x", "." * 200_000 + FOOTER,
    FOOTER + "Claude" + " code" * 40_000 + " x", FOOTER + "Claude" + " " * 200_000 + "x",
    FOOTER + "Claude https://" + "a" * 200_000 + " x", TRAILER + "Claude <" + "@" * 200_000,
    TRAILER + "x <1+" + "claude" * 30_000, TRAILER + "x <no" + "reply@" + "a." * 100_000,
    "ssh://" * 30_000, "C:" + "\\" * 200_000, "a.b+" * 50_000, "-Users-" * 30_000, "blue " * 40_000,
    "-----BEGIN " + "PRIVATE KEY " * 20_000, "secret_access_key" + " " * 200_000,
])
def test_very_long_lines_are_fast(repo, terms, line):
    repo.write("f.txt", line)
    repo.commit(line)
    start = time.monotonic()
    repo.check("--base", repo.base, "--terms", terms)
    assert time.monotonic() - start < 15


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


@pytest.mark.parametrize("data", [
    *(f"ok\n{MAC}/x\n".encode(enc) for enc in ("utf-16", "utf-16-le", "utf-16-be", "utf-32")),
    b"\0ok\n" + MAC.encode(), b"ok\nlib\0" + LINUX.encode() + b"/x\0end", b"ok\nlib\0" + KEYS["npm"][1].encode() + b"\0",
], ids=["utf-16", "utf-16-le", "utf-16-be", "utf-32", "leading-nul", "c-string", "c-string-key"])
def test_binary_and_utf16_files_are_scanned(repo, data):
    rule = "npm-token" if KEYS["npm"][1].encode() in data else "home-path"
    repo.write("f.bin", data)
    sha = repo.commit("add")
    assert repo.check("--base", repo.base) == (1, [f"f.bin:2: {rule}", f"commit {sha}: f.bin:2: {rule}"])


def test_stripping_a_nul_does_not_launder_a_leak(repo):
    repo.write("f.bin", b"\0\n" + MAC.encode())
    first = repo.commit("add")
    repo.write("f.bin", MAC)
    repo.commit("strip")
    repo.git("rm", "-q", "f.bin")
    repo.commit("delete")
    assert repo.check("--base", repo.base) == (1, [f"commit {first}: f.bin:2: home-path"])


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
