"""bin/ext-agent, and `orch review` with the real ext-agent, against stub AI tools.

Everything runs in a copy of the repo with its own HOME and PATH. The stubs record each start, so
"nothing was sent" means no stub was started at all, not even for `agy models`.
"""

import json
import os
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REFUSED = "ext-agent: refused: "
TASK = "demo-task"

# One script plays agy, codex and cursor-agent. STUB_<NAME> in the environment picks what it does.
STUB = r'''
import json, os, signal, subprocess, sys, time
name, args = sys.argv[1], sys.argv[2:]
files = sorted(os.path.relpath(os.path.join(d, f)) for d, _, fs in os.walk(".") for f in fs if f != ".git")
call = {"name": name, "args": args, "cwd": os.getcwd(), "pwd": os.environ.get("PWD"), "files": files, "pid": os.getpid(),
        "stdin": sys.stdin.read(), "git_env": [k for k in os.environ if k.startswith("GIT_")]}
with open(os.path.join(os.environ["STUB_CALLS"], f"{time.time_ns()}-{os.getpid()}"), "w") as f:
    json.dump(call, f)
if name == "agy" and args == ["models"]:
    print("gemini-3-neon-xhigh\tx\ngemini-3.10-neon-xhigh\tx\ngemini-3.9-neon-xhigh\tx\ngemini-3.5-helium-xhigh\tx")
    sys.exit()
if name == "agy" and args == ["usage"]:
    print(os.environ.get("STUB_USAGE", ""))
    sys.exit()
during = os.environ.get(f"STUB_{name.upper().replace('-', '_')}_DURING")
if during:
    subprocess.run(during, shell=True, check=True)
mode = os.environ.get(f"STUB_{name.upper().replace('-', '_')}", "ok")
if mode == "hang":
    signal.signal(signal.SIGALRM, signal.SIG_IGN)  # as Go programs do
    child = subprocess.Popen(["sleep", "300"])
    with open(os.environ["STUB_HANGING"], "w") as f:
        f.write(f"{os.getpid()} {child.pid}")
    time.sleep(300)
if mode == "quota":
    sys.exit("error: RESOURCE_EXHAUSTED quota reached. Resets in 1h2m3s")
if mode == "fail":
    sys.exit("error: something broke")
text = "" if mode == "empty" else f"answer from {name}"
if name == "codex":
    if text:
        target = args[args.index("-o") + 1] if "-o" in args else args[args.index("--output-last-message") + 1]
        open(target, "w").write(text)
else:
    print(json.dumps({"response": text, "status": "SUCCESS", "conversation_id": "c-1"}))
'''


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.test"]
    return subprocess.run(["git", *ident, *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


def make_repo(path):
    """A repo on main plus a linked worktree, one commit ahead."""
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    (path / "sub dir").mkdir()
    (path / "sub dir" / "kept.txt").write_text("kept\n")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "init")
    wt = path / ".worktrees" / "task"
    git(path, "worktree", "add", "-q", "-b", "orch/task", str(wt))
    (wt / "x.py").write_text("x = 1\n")
    git(wt, "add", "x.py")
    git(wt, "commit", "-q", "-m", "add x")
    return wt


class World:
    def __init__(self, tmp):
        self.tmp = tmp.resolve() / "with space"
        self.hub = self.tmp / "hub"
        for name in ("bin", "lib", "rules"):
            shutil.copytree(ROOT / name, self.hub / name, ignore=shutil.ignore_patterns("__pycache__"))
        self.home, self.config, self.state = self.tmp / "home", self.tmp / "config", self.tmp / "state"
        self.calls_dir, self.temp, self.plain = self.tmp / "calls", self.tmp / "temp", self.tmp / "plain"
        for folder in (self.home, self.config, self.state, self.calls_dir, self.temp, self.plain):
            folder.mkdir()
        self.out = self.home / ".claude" / "ext-agents"
        self.stubs, self.base_tools = self.tmp / "stubs", self.tmp / "tools"
        self.stubs.mkdir()
        self.base_tools.mkdir()
        (self.tmp / "stub.py").write_text(STUB)
        for name in ("agy", "codex", "cursor-agent"):
            self.script(self.stubs / name, f'exec {shlex.quote(sys.executable)} {shlex.quote(str(self.tmp / "stub.py"))} {name} "$@"')
        for name, real in (("python3", sys.executable), ("git", shutil.which("git"))):
            self.script(self.base_tools / name, f'exec {shlex.quote(real)} "$@"')
        self.repo = self.tmp / "repo"
        self.wt = make_repo(self.repo)
        self.env = {
            "HOME": str(self.home), "ORCH_CONFIG_DIR": str(self.config), "ORCH_STATE_DIR": str(self.state),
            "PATH": f"{self.stubs}:{self.base_tools}:/usr/bin:/bin", "TMPDIR": str(self.temp),
            "STUB_CALLS": str(self.calls_dir), "STUB_HANGING": str(self.tmp / "hanging"), "LANG": "en_US.UTF-8",
        }
        self.allow()

    @staticmethod
    def script(path, body):
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def register(self, repos):
        (self.config / "repos.json").write_text(json.dumps({"repos": repos}))

    def allow(self, **answers):
        self.register({"demo": {"path": str(self.repo), "external_agents": True}, **answers})

    def use_task(self, wt):
        task = {"task_id": TASK, "repo": "demo", "worktree": str(wt), "branch": "orch/task", "base_branch": "main",
                "status": "in_review", "brief": "do it", "repo_path": str(self.repo)}
        (self.state / "ledger.json").write_text(json.dumps({"tasks": {TASK: task}}))

    def argv(self, prov, *args, job="other", folder=None, prompt="PROMPT-TEXT"):
        where = ["-d", str(folder)] if folder else []
        return [str(self.hub / "bin" / "ext-agent"), prov, "-j", job, *where, *args, *([prompt] if prompt else [])]

    def ext(self, prov, *args, env=None, cwd=None, exe=None, **kw):
        cmd = self.argv(prov, *args, **kw)
        if exe:
            cmd[0] = str(exe)
        return subprocess.run(cmd, env={**self.env, **(env or {})}, cwd=cwd or self.plain, capture_output=True, text=True,
                              timeout=90, stdin=subprocess.DEVNULL)

    def review(self, reviewer="codex", env=None):
        cmd = [str(self.hub / "bin" / "orch"), "review", TASK, "--reviewer", reviewer]
        return subprocess.run(cmd, env={**self.env, **(env or {})}, cwd=self.plain, capture_output=True, text=True,
                              timeout=90, stdin=subprocess.DEVNULL)

    @property
    def all_calls(self):
        return [json.loads(p.read_text()) for p in sorted(self.calls_dir.iterdir())]

    @property
    def calls(self):
        """Without agy's own lookups, which carry no prompt."""
        return [c for c in self.all_calls if c["args"] not in (["models"], ["usage"])]

    @property
    def called(self):
        return [c["name"] for c in self.calls]

    def saved(self, pattern):
        return sorted(self.out.glob(pattern))

    def assert_clean(self):
        assert list(self.temp.iterdir()) == []
        assert git(self.repo, "worktree", "list", "--porcelain").count("worktree ") == 2


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def prompt_of(call):
    args = call["args"]
    return args[args.index("-p") + 1] if call["name"] == "agy" else args[-1] if args[-1] != "-" else call["stdin"]


# ------------------------------------------------------------------ refusals
# Each sets up one reason to refuse and returns the folder to work on and a part of the message.
def no_answer(w):
    w.register({"demo": {"path": str(w.repo)}})
    return w.wt, f"alias 'demo' has no answer in {w.config / 'repos.json'}: add \"external_agents\": true"


def answer_is_no(w):
    w.register({"demo": {"path": str(w.repo), "external_agents": False}})
    return w.wt, "external_agents is false for alias 'demo'"


def unknown_repo(w):
    wt = make_repo(w.tmp / "unknown")
    return wt, "registered"


def nested_repo(w):
    return make_repo(w.repo / "nested"), "registered"


def missing_list(w):
    (w.config / "repos.json").unlink()
    return w.wt, "cannot read"


def unreadable_list(w):
    if os.geteuid() == 0:
        pytest.skip("root can read everything")
    (w.config / "repos.json").chmod(0)
    return w.wt, "Cannot read"


def list_is_a_folder(w):
    (w.config / "repos.json").unlink()
    (w.config / "repos.json").mkdir()
    return w.wt, "is not a file"


def broken_json(w):
    (w.config / "repos.json").write_text('{"repos": {')
    return w.wt, "not valid JSON"


def wrong_type(w):
    w.allow(other={"path": "/gone", "external_agents": "yes"})
    return w.wt, "must be true or false for alias 'other'"


def null_answer(w):
    w.register({"demo": {"path": str(w.repo), "external_agents": None}})
    return w.wt, "must be true or false for alias 'demo'"


def malformed_entry(w):
    w.allow(other={"external_agents": True})
    return w.wt, "alias 'other' has no valid entry"


def duplicate_key(w):
    entry = f'"path": {json.dumps(str(w.repo))}, "external_agents": false, "external_agents": true'
    (w.config / "repos.json").write_text(f'{{"repos": {{"demo": {{{entry}}}}}}}')
    return w.wt, "duplicate key"


def second_alias_says_no(w):
    w.allow(old={"path": str(w.repo), "external_agents": False})
    return w.wt, "false for alias 'old'"


def second_alias_has_no_answer(w):
    w.allow(old={"path": str(w.wt)})
    return w.wt, "alias 'old' has no answer"


def reassigned_alias(w):
    make_repo(w.tmp / "open")
    w.register({"demo": {"path": str(w.tmp / "open"), "external_agents": True}})
    return w.wt, "regist"


def subfolder_registered(w):
    w.register({"demo": {"path": str(w.repo / "sub dir"), "external_agents": True}})
    return w.wt, "regist"


def copied_git_file(w):
    shutil.copytree(w.wt, w.tmp / "copy")
    return w.tmp / "copy", "regist"


def conflicting_places(w):
    del w.env["ORCH_CONFIG_DIR"]
    for folder in (w.home / ".config" / "orchestrator", w.hub):
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy2(w.config / "repos.json", folder / "repos.json")
    return w.wt, "two separate files"


def git_dir_points_to_an_open_repo(w):
    make_repo(w.tmp / "open")
    w.register({"demo": {"path": str(w.tmp / "open"), "external_agents": True}})
    w.env.update(GIT_DIR=str(w.tmp / "open" / ".git"), GIT_WORK_TREE=str(w.tmp / "open"))
    return w.wt, "regist"


REASONS = [
    no_answer, answer_is_no, unknown_repo, nested_repo, missing_list, unreadable_list, list_is_a_folder, broken_json,
    wrong_type, null_answer, malformed_entry, duplicate_key, second_alias_says_no, second_alias_has_no_answer,
    reassigned_alias, subfolder_registered, copied_git_file, conflicting_places, git_dir_points_to_an_open_repo,
]
every_reason = pytest.mark.parametrize("reason", REASONS, ids=lambda f: f.__name__)


def assert_refused(res, part):
    assert res.returncode == 2, res
    assert res.stdout == ""
    assert res.stderr.startswith(REFUSED) and res.stderr.count("\n") == 1, res.stderr
    assert part in res.stderr


@every_reason
def test_ext_agent_refuses_and_starts_nothing(world, reason):
    folder, part = reason(world)
    for prov, job in (("agy", "review"), ("codex", "research"), ("cursor", "qa")):
        assert_refused(world.ext(prov, folder=folder, job=job), part)
    assert world.all_calls == []
    assert not world.saved("*.brief.md")
    assert list(world.temp.iterdir()) == []


@every_reason
def test_orch_review_refuses_and_starts_nothing(world, reason):
    folder, part = reason(world)
    world.use_task(folder)
    res = world.review()
    assert res.returncode == 1 and part in res.stderr, res.stderr
    assert world.all_calls == []


def test_the_current_folder_counts_like_an_explicit_one(world):
    folder, part = answer_is_no(world)
    assert_refused(world.ext("agy", cwd=folder), part)
    assert world.all_calls == []


def test_inside_a_git_dir_or_a_damaged_repo_is_refused(world):
    assert_refused(world.ext("agy", folder=world.repo / ".git"), "cannot tell which repo")
    broken = world.tmp / "broken"
    (broken / "sub").mkdir(parents=True)
    (broken / ".git").write_text("gitdir: /gone\n")
    assert_refused(world.ext("agy", cwd=broken / "sub"), "cannot tell which repo")
    assert world.all_calls == []


def test_another_repo_without_an_answer_blocks_nothing(world):
    make_repo(world.tmp / "unanswered")
    world.allow(new={"path": str(world.tmp / "unanswered")})
    assert world.ext("agy", folder=world.wt).returncode == 0
    assert_refused(world.ext("agy", folder=world.tmp / "unanswered"), "alias 'new' has no answer")


def test_there_is_no_other_repo_list(world):
    answer_is_no(world)
    (world.tmp / "mine.json").write_text(json.dumps({"repos": {"demo": {"path": str(world.repo), "external_agents": True}}}))
    assert_refused(world.ext("agy", folder=world.wt, env={"EXT_AGENT_REPOS": str(world.tmp / "mine.json")}), "is false")


def test_the_example_list_keeps_outside_ai_out():
    repos = json.loads((ROOT / "repos.example.json").read_text())["repos"]
    assert [entry["external_agents"] for entry in repos.values()] == [False]


# ------------------------------------------------------------------ outside a repo
def test_outside_a_repo_an_explicit_folder_is_refused(world):
    (world.plain / "private.txt").write_text("x")
    assert_refused(world.ext("agy", folder=world.plain), "is not in a git repo")
    assert_refused(world.ext("codex", folder=world.tmp / "gone"), "is not a folder")
    assert world.all_calls == []


@pytest.mark.parametrize("prov, called", [("agy", ["agy"]), ("codex", ["agy", "codex"]), ("cursor", ["cursor-agent"])])
def test_outside_a_repo_the_agent_gets_an_empty_folder(world, prov, called):
    (world.plain / "private.txt").write_text("x")
    res = world.ext(prov, job="research")
    assert res.returncode == 0, res.stderr
    assert world.called == called
    for call in world.calls:
        assert call["files"] == [] and call["cwd"] != str(world.plain) and call["pwd"] == call["cwd"]
        assert str(world.plain) not in " ".join(call["args"])
    assert list(world.temp.iterdir()) == []


# ------------------------------------------------------------------ an allowed repo
def plant_private_text(w):
    """Private local text in every place that git could carry into a prompt."""
    (w.repo / ".git" / "info").mkdir(exist_ok=True)
    (w.repo / ".git" / "info" / "exclude").write_text("IGNORED-MARK.txt\n")
    for folder in ("secrets", "Data", "config/Credentials", "more/data"):
        (w.wt / folder).mkdir(parents=True)
        (w.wt / folder / "k.txt").write_text("COMMITTED-SECRET-MARK\n")
    (w.wt / ".env.local").write_text("COMMITTED-SECRET-MARK\n")
    (w.wt / "x.py").write_text("x = 2\n")
    git(w.wt, "add", "-A")
    git(w.wt, "commit", "-q", "-m", "change x")
    (w.wt / "IGNORED-MARK.txt").write_text("IGNORED-MARK")
    (w.wt / "UNTRACKED-MARK.txt").write_text("UNTRACKED-MARK")
    git(w.wt, "branch", "-m", "BRANCH-MARK")
    git(w.wt, "branch", "REF-MARK")
    git(w.wt, "branch", "BASE-MARK", "main")
    git(w.wt, "tag", "TAG-MARK")
    git(w.wt, "notes", "add", "-m", "NOTE-MARK")
    hook = w.repo / ".git" / "hooks" / "post-checkout"
    hook.parent.mkdir(exist_ok=True)
    w.script(hook, f"echo HOOK-MARK > HOOK-MARK.txt; cp {shlex.quote(str(w.wt))}/IGNORED-MARK.txt .")
    (w.repo / ".git" / "info" / "attributes").write_text("*.py diff=conv\n")
    w.script(w.tmp / "conv", 'echo CONFIG-MARK; cat "$1"')
    (w.home / ".gitconfig").write_text(
        "[log]\n decorate = full\n showSignature = true\n[color]\n ui = always\n[format]\n pretty = CONFIG-MARK %h %d\n"
        "[notes]\n displayRef = *\n[diff]\n srcPrefix = CONFIG-MARK/\n dstPrefix = CONFIG-MARK/\n submodule = log\n"
        f' external = "\'{w.tmp}/conv\'"\n[diff "conv"]\n textconv = "\'{w.tmp}/conv\'"\n'
    )


@pytest.mark.parametrize("prov", ["agy", "codex", "cursor"])
@pytest.mark.parametrize("base", ["BASE-MARK", "GONE-MARK"])
def test_allowed_repo_runs_in_a_clean_checkout_without_private_text(world, prov, base):
    plant_private_text(world)
    res = world.ext(prov, "-b", base, "-n", "NAME-MARK", folder=world.wt, job="review", env={"GIT_EXTERNAL_DIFF": "false"})
    assert res.returncode == 0, res.stderr
    assert world.called == {"agy": ["agy"], "codex": ["agy", "codex"], "cursor": ["cursor-agent"]}[prov]
    for call in world.calls:
        assert "x.py" in call["files"]
        assert not [f for f in call["files"] if "MARK" in f]
        assert call["cwd"].startswith(str(world.temp)) and call["git_env"] == []
        prompt = prompt_of(call)
        assert "PROMPT-TEXT" in prompt and "clean checkout of commit" in prompt
        assert "MARK" not in prompt and "\x1b" not in prompt
        if call["name"] == "agy":
            assert ("+x = 2" in prompt and " change x\n" in prompt) == (base == "BASE-MARK")
    world.assert_clean()


def test_saved_brief_is_what_the_agent_got_and_only_the_user_can_read_it(world):
    world.ext("agy", folder=world.wt, job="review")
    assert world.saved("*.brief.md")[0].read_text().rstrip("\n") == prompt_of(world.calls[0]).rstrip("\n")
    assert stat.S_IMODE(world.out.stat().st_mode) == 0o700
    assert {stat.S_IMODE(p.stat().st_mode) for p in world.out.iterdir()} == {0o600}


def test_orch_review_runs_agy_through_the_ext_agent_next_to_it(world):
    world.use_task(world.wt)
    trap = world.home / ".claude" / "bin" / "ext-agent"
    trap.parent.mkdir(parents=True)
    world.script(trap, "echo old-copy >&2; exit 4")
    res = world.review()
    assert res.returncode == 0, res.stderr
    assert world.called == ["agy", "codex"]
    assert "answer from agy" in res.stdout and "answer from codex" in res.stdout and "old-copy" not in res.stderr
    world.assert_clean()


def test_ext_agent_refusal_ends_orch_review(world):
    """Permission goes away between orch's own check and ext-agent's, and comes back."""
    world.use_task(world.wt)
    real, listing = world.hub / "bin" / "ext-agent", world.config / "repos.json"
    real.rename(real.with_name("ext-agent-real"))
    q = shlex.quote
    world.script(real, f"cp {q(str(listing))} {q(str(world.tmp / 'yes'))}; echo '{{}}' > {q(str(listing))}\n"
                       f'"$0-real" "$@"; rc=$?; cp {q(str(world.tmp / "yes"))} {q(str(listing))}; exit $rc')
    res = world.review()
    assert res.returncode == 1 and "Nothing was sent." in res.stderr, res.stderr
    assert world.all_calls == []


def test_a_subfolder_a_symlink_and_another_letter_case_are_the_same_repo(world):
    (world.tmp / "link").symlink_to(world.repo)
    folders = [world.repo / "sub dir", world.tmp / "link" / "sub dir"]
    if (world.tmp / "REPO").exists():  # a file system that ignores letter case
        folders.append(world.tmp / "REPO" / "sub dir")
    for folder in folders:
        res = world.ext("cursor", cwd=folder, env={"PWD": str(folder)})
        assert res.returncode == 0, res.stderr
        res = world.ext("cursor", folder=folder)
        assert res.returncode == 0, res.stderr
    assert {Path(c["cwd"]).name for c in world.calls} == {"sub dir"}
    assert all(c["files"] == ["kept.txt"] for c in world.calls)


def test_a_folder_that_is_not_committed_is_an_error(world):
    (world.repo / "new").mkdir()
    res = world.ext("cursor", folder=world.repo / "new")
    assert res.returncode == 4 and "is not in the last commit" in res.stderr
    assert world.all_calls == []
    world.assert_clean()


def test_runs_through_a_symlink_from_any_folder(world):
    link = world.tmp / "elsewhere" / "ext"
    link.parent.mkdir()
    link.symlink_to(world.hub / "bin" / "ext-agent")
    res = world.ext("codex", folder=world.wt, exe=link, cwd="/")
    assert res.returncode == 0 and world.called == ["agy", "codex"], res.stderr


def test_python_files_in_the_current_folder_are_not_run(world):
    for name in ("json", "re", "glob", "orch_paths"):
        (world.plain / f"{name}.py").write_text("raise SystemExit('planted')\n")
    res = world.ext("codex")
    assert res.returncode == 0 and "planted" not in res.stderr + res.stdout, res.stderr


# ------------------------------------------------------------------ permission withdrawn on the way
def test_permission_withdrawn_between_agy_and_codex(world):
    listing = shlex.quote(str(world.config / "repos.json"))
    res = world.ext("codex", folder=world.wt, env={"STUB_AGY_DURING": f"echo '{{\"repos\": {{}}}}' > {listing}"})
    assert res.returncode == 2 and res.stderr.splitlines()[-1].startswith(REFUSED), res.stderr
    assert world.called == ["agy"]
    world.assert_clean()


def test_refusal_in_the_agy_step_is_final_for_codex(world):
    """agy's own second check says no; permission is back before Codex would start."""
    q, listing = shlex.quote, world.config / "repos.json"
    shutil.copy2(listing, world.tmp / "yes")
    agy = (world.stubs / "agy").read_text().splitlines()[1]
    world.script(world.stubs / "agy", f"[ \"$1\" = usage ] && echo '{{}}' > {q(str(listing))}\n{agy}")
    real = world.base_tools / "python3"
    body = real.read_text().splitlines()[1].removeprefix("exec ")
    world.script(real, f"{body}; rc=$?\n[ $rc = 2 ] && cp {q(str(world.tmp / 'yes'))} {q(str(listing))}\nexit $rc")
    res = world.ext("codex", folder=world.wt)
    assert res.returncode == 2 and res.stderr.startswith(REFUSED), res.stderr
    assert json.loads(listing.read_text())["repos"] and world.called == []


# ------------------------------------------------------------------ exit codes
@pytest.mark.parametrize(
    "args, part",
    [
        ([], "usage:"),
        (["nope"], "usage:"),
        (["agy", "text"], "-j <job> is required"),
        (["agy", "-j", "nope", "text"], "-j <job> is required"),
        (["agy", "-j", "qa"], "a prompt or -f <file>"),
        (["agy", "-j", "qa", "-f", "/gone.md"], "cannot read the prompt file"),
        (["agy", "-j", "qa", "-t", "20m", "text"], "-t must be"),
        (["agy", "-j", "qa", "-x", "text"], "bad option"),
        (["codex", "-j", "qa", "-r", "id", "text"], "-r is not supported"),
        (["agy", "-j", "architect", "## Goal"], "architect brief is missing: ## Hard constraints"),
    ],
)
def test_usage_errors_exit_2_without_the_refusal_sign(world, args, part):
    res = subprocess.run([str(world.hub / "bin" / "ext-agent"), *args], env=world.env, cwd=world.plain,
                         capture_output=True, text=True, timeout=30)
    assert res.returncode == 2 and part in res.stderr, res.stderr
    assert REFUSED not in res.stderr
    assert world.all_calls == []


@pytest.mark.parametrize("prov, stub", [("agy", "AGY"), ("codex", "CODEX"), ("cursor", "CURSOR_AGENT")])
@pytest.mark.parametrize("mode, code, part", [("ok", 0, "answer: "), ("quota", 3, "QUOTA_EXHAUSTED"), ("fail", 4, "FAILED"), ("empty", 4, "FAILED")])
def test_exit_codes(world, prov, stub, mode, code, part):
    res = world.ext(prov, folder=world.wt, env={f"STUB_{stub}": mode})
    assert res.returncode == code and part in res.stdout, res
    if mode == "ok":
        assert Path(res.stdout.split("answer: ")[1].strip()).read_text().startswith("answer from")
    assert f"{prov}   " in (world.out / "usage.log").read_text().splitlines()[-1]
    world.assert_clean()


def test_quota_writes_a_cooldown_that_the_next_call_respects(world):
    world.ext("cursor", folder=world.wt, env={"STUB_CURSOR_AGENT": "quota"})
    until = int((world.out / ".quota-until-cursor").read_text())
    assert abs(until - time.time() - 3723) < 60
    res = world.ext("cursor", folder=world.wt)
    assert res.returncode == 3 and "cooldown until" in res.stdout
    assert len(world.calls) == 1
    (world.out / ".quota-until-cursor").write_text("")  # a damaged file is not a cooldown
    assert world.ext("cursor", folder=world.wt).returncode == 0


def test_used_up_agy_quota_is_seen_before_a_turn_is_spent(world):
    reset = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 7200))
    res = world.ext("agy", folder=world.wt, env={"STUB_USAGE": f"Gemini Models\tx\t0%\t{reset}"})
    assert res.returncode == 3 and world.calls == []
    assert abs(int((world.out / ".quota-until-agy-gemini").read_text()) - time.time() - 7200) < 60


def test_newest_model_version_is_picked(world):
    world.ext("agy", folder=world.wt, job="review")
    args = world.calls[0]["args"]
    assert args[args.index("--model") + 1] == "gemini-3.10-neon-xhigh"


@pytest.mark.parametrize("mode", ["quota", "fail", "empty", "missing", "hang"])
def test_agy_first_failure_never_stops_codex(world, mode):
    if mode == "missing":
        (world.stubs / "agy").unlink()
    args = ["-t", "2"] if mode == "hang" else []
    res = world.ext("codex", *args, folder=world.wt, env={"STUB_AGY": mode})
    assert res.returncode == 0 and "answer from codex" in Path(res.stdout.split("answer: ")[1].strip()).read_text()
    assert res.stderr.startswith("WARN agy-first skipped (exit ") and res.stderr.count("\n") == 1, res.stderr
    assert mode != "missing" or "agy is not installed" in res.stderr
    world.assert_clean()


@pytest.mark.parametrize("prov, cli", [("agy", "agy"), ("codex", "codex"), ("cursor", "cursor-agent")])
def test_missing_provider_is_one_line_and_exit_4(world, prov, cli):
    (world.stubs / cli).unlink()
    res = world.ext(prov, folder=world.wt)
    assert res.returncode == 4 and res.stdout == ""
    assert res.stderr == f"ext-agent: {cli} is not installed, or not on PATH\n"
    assert world.all_calls == []


@pytest.mark.parametrize("python", ["exit 1", "exit 127"])  # too old; a shim with nothing behind it
def test_unusable_python_is_one_line_and_exit_4(world, python):
    world.script(world.base_tools / "python3", python)
    res = world.ext("agy", folder=world.wt)
    assert res.returncode == 4 and res.stderr.count("\n") == 1 and "Python 3.10 or newer" in res.stderr
    assert world.all_calls == []


def test_two_calls_in_the_same_second_keep_their_own_files(world):
    procs = [subprocess.Popen(world.argv("cursor", prompt=f"PROMPT-{i}"), env=world.env, cwd=world.plain,
                              stdout=subprocess.PIPE, text=True) for i in range(6)]
    answers = [p.communicate(timeout=60)[0].split("answer: ")[1].strip() for p in procs]
    assert len(set(answers)) == 6
    for i, answer in enumerate(answers):
        assert f"PROMPT-{i}" in Path(answer.removesuffix(".md") + ".brief.md").read_text()


def test_architect_follow_up_needs_no_full_brief(world):
    """-r continues a conversation that already has the brief."""
    res = world.ext("agy", "-r", "c-9", folder=world.wt, job="architect", prompt="What about option B?")
    assert res.returncode == 0, res.stderr
    args = world.calls[0]["args"]
    assert args[args.index("--conversation") + 1] == "c-9" and "What about option B?" in prompt_of(world.calls[0])


def test_cursor_review(world):
    res = world.ext("cursor", folder=world.wt, job="review")
    assert res.returncode == 0, res.stderr
    assert "answer from cursor-agent" in Path(res.stdout.split("answer: ")[1].strip()).read_text()
    assert world.called == ["cursor-agent"] and "Review only what the TASK names" in prompt_of(world.calls[0])
    world.assert_clean()


# ------------------------------------------------------------------ timeouts and signals
def gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def wait_for(check, seconds=20):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "timed out waiting"
        time.sleep(0.05)


def assert_stopped(world):
    wait_for(lambda: all(gone(int(pid)) for pid in (world.tmp / "hanging").read_text().split()))
    world.assert_clean()


@pytest.mark.parametrize("prov, stub", [("agy", "AGY"), ("codex", "CODEX"), ("cursor", "CURSOR_AGENT")])
def test_timeout_stops_the_agent_and_removes_the_worktree(world, prov, stub):
    res = world.ext(prov, "-t", "2", folder=world.wt, env={f"STUB_{stub}": "hang"})
    assert res.returncode == 4 and "timed out after 2s" in res.stdout, res
    assert_stopped(world)


@pytest.mark.parametrize("how", ["Ctrl-C", "INT", "TERM", "HUP"])
@pytest.mark.parametrize("prov, stub", [("cursor", "CURSOR_AGENT"), ("codex", "AGY")])
def test_signal_stops_the_agent_and_removes_the_worktree(world, prov, stub, how):
    env = {**world.env, f"STUB_{stub}": "hang"}
    proc = subprocess.Popen(world.argv(prov, folder=world.wt), env=env, cwd=world.plain, start_new_session=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_for(lambda: (world.tmp / "hanging").exists() and (world.tmp / "hanging").read_text())
    signum = signal.SIGINT if how == "Ctrl-C" else getattr(signal, f"SIG{how}")
    os.killpg(proc.pid, signum) if how == "Ctrl-C" else proc.send_signal(signum)
    assert proc.wait(timeout=40) == 128 + signum
    assert_stopped(world)
    assert "codex" not in world.called


def test_ctrl_c_in_orch_review_stops_agy_and_removes_the_worktree(world):
    world.use_task(world.wt)
    cmd = [str(world.hub / "bin" / "orch"), "review", TASK]
    proc = subprocess.Popen(cmd, env={**world.env, "STUB_AGY": "hang"}, cwd=world.plain, start_new_session=True,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_for(lambda: (world.tmp / "hanging").exists() and (world.tmp / "hanging").read_text())
    os.killpg(proc.pid, signal.SIGINT)
    assert proc.wait(timeout=40) != 0
    assert_stopped(world)
    assert world.called == ["agy"]
