"""Every tool must find the same config and state (ADR 0018, decision 2).

The real scripts run from a temp copy of the repo with a temp HOME. Each candidate state folder
carries its own marker, so a test sees which one a tool really read.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ("orch", "orch-hud", "ask-local", "agentboard", "focus")
every_tool = pytest.mark.parametrize("tool", TOOLS)

# focus only uses the ledger for labels it never prints, and orch-hud is full screen: ask the loaded script.
LOAD = """
import importlib.util, sys
from importlib.machinery import SourceFileLoader
loader = SourceFileLoader("tool", sys.argv[1])
mod = importlib.util.module_from_spec(importlib.util.spec_from_file_location("tool", sys.argv[1], loader=loader))
sys.modules["tool"] = mod
loader.exec_module(mod)
"""
ASK_HUD = LOAD + """
if mod.PATH_ERROR:
    sys.argv[1:] = []
    sys.exit(mod.main())
print([e.uid for e in mod.discover_claude_workers() + mod.discover_reviewers() + mod.discover_local_agents()])
print([e.worktree for e in mod.discover_claude_workers()])
"""
ASK_FOCUS = LOAD + """
import os
ab = mod._agentboard()
passed = []
class Board(ab.Board):
    def __init__(self, claude_root, codex_root, ledger_path, *args, **kw):
        passed.append(ledger_path)
        super().__init__(claude_root, codex_root, ledger_path, *args, **kw)
ab.Board = Board
mod._agentboard = lambda: ab
mod.SysAdapter(dict(mod.DEFAULTS)).tokens(0, 1)
if not passed[0]:
    sys.exit(1)  # the reason is already on stderr
print(open(passed[0]).read() if os.path.exists(passed[0]) else "")
"""


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.test"]
    return subprocess.run(["git", *ident, *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


class Hub:
    """A copy of the repo (`root`), a HOME, and the old and new locations."""

    def __init__(self, tmp: Path):
        self.tmp = tmp.resolve()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.root = self.tmp / "hub"
        for name in ("bin", "lib", "rules"):
            if (ROOT / name).is_dir():
                shutil.copytree(ROOT / name, self.root / name, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("local-models.json", "repos.example.json", ".gitignore"):
            shutil.copy2(ROOT / name, self.root / name)
        self.new_state = self.home / ".local" / "state" / "orchestrator"
        self.old_state = self.root / "state"
        self.new_config = self.home / ".config" / "orchestrator"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("ORCH_", "AGENTBOARD_", "LOCAL_LLM_", "GIT_", "FOCUS_"))}
        self.env["HOME"] = str(self.home)
        # agentboard labels a session from the ledger; a fresh empty price table keeps it offline.
        session = self.home / ".claude" / "projects" / "p" / "sid-1.jsonl"
        session.parent.mkdir(parents=True)
        usage = {"input_tokens": 1, "output_tokens": 1}
        session.write_text(json.dumps({
            "type": "assistant", "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()),
            "requestId": "r", "sessionId": "sid-1", "cwd": "/repo",
            "message": {"id": "m", "model": "claude-x", "usage": usage},
        }) + "\n")
        prices = self.home / ".cache" / "agentboard" / "prices.json"
        prices.parent.mkdir(parents=True)
        prices.write_text("{}")

    def use_git(self):
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")

    def worktree(self) -> Path:
        self.use_git()
        wt = self.root / ".worktrees" / "task"
        git(self.root, "worktree", "add", "-q", "-b", "task", str(wt))
        return wt

    def add_state(self, folder: Path, marker: str, ledger=True):
        """Every kind of file gets its own marker, so a tool that mixes two folders is caught."""
        for sub in ("logs", "local/handoff", "local/runs"):
            (folder / sub).mkdir(parents=True, exist_ok=True)
        (folder / "logs" / f"{marker}-log-review-codex-1.md").write_text("APPROVE")
        (folder / "local" / "handoff" / "thread").write_text("t")
        (folder / "local" / "handoff" / "last_reply.md").write_text(f"{marker}-reply")
        run = {"run_id": f"{marker}-run", "pid": 1, "model": "m", "cwd": f"/x/{marker}-run", "prompt": "p", "ts": time.time()}
        (folder / "local" / "runs" / f"{marker}-run.jsonl").write_text(
            json.dumps({"event": "start", **run}) + "\n" + json.dumps({"event": "end", "status": "ok", **run}) + "\n")
        if ledger:
            self.write_ledger(folder / "ledger.json", marker)

    def write_ledger(self, path: Path, marker: str):
        name = f"{marker}-task"
        task = {"task_id": name, "repo": "demo", "status": "in_review", "session_id": "sid-1", "branch": "b",
                "base_branch": "main", "worktree": str(self.tmp), "repo_path": str(self.tmp)}
        path.write_text(json.dumps({"tasks": {name: task}}))

    def add_config(self, folder: Path, path="/demo", **extra):
        folder.mkdir(parents=True, exist_ok=True)
        entry = {"name": "demo", "path": str(path), "default_branch": "main", **extra}
        (folder / "repos.json").write_text(json.dumps({"repos": {"demo": entry}}))

    def run(self, tool, *args, script=None, env=None):
        script = str(script or self.root / "bin" / tool)
        return subprocess.run([sys.executable, script, *args], env={**self.env, **(env or {})}, cwd=self.tmp,
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)

    def look(self, tool, root=None, script=None, env=None):
        """Run `tool` so that it reads the state and reports what it found."""
        script = script or (root or self.root) / "bin" / tool
        full = {**self.env, "COLUMNS": "200", **(env or {})}
        if tool in ("orch-hud", "focus"):
            code = ASK_HUD if tool == "orch-hud" else ASK_FOCUS
            return subprocess.run([sys.executable, "-c", code, str(script)], env=full, cwd=self.tmp,
                                  capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        args = {"orch": ["status", "--all"], "ask-local": ["--last-reply"], "agentboard": ["--once", "--no-limits"]}
        return self.run(tool, *args[tool], script=script, env=full)

    def assert_reads(self, tool, marker, **kw):
        res = self.look(tool, **kw)
        assert res.returncode == 0, res.stderr
        kinds = {"orch-hud": ("task", "log", "run"), "ask-local": ("reply",)}.get(tool, ("task",))
        for kind in kinds:
            assert f"{marker}-{kind}" in res.stdout, res.stdout + res.stderr
        for other in {"OLDMARK", "NEWMARK", "ENVMARK", "WTMARK"} - {marker}:
            assert other not in res.stdout

    def assert_refuses(self, tool, *words, **kw):
        res = self.look(tool, **kw)
        assert res.returncode != 0, res.stdout
        assert "Traceback" not in res.stderr
        assert len(res.stderr.strip().splitlines()) == 1, res.stderr
        for word in words:
            assert str(word) in res.stderr
        assert "MARK" not in res.stdout

    def snapshot(self):
        # Bytecode caches are not config or state.
        return sorted(str(p) for p in self.tmp.rglob("*") if "__pycache__" not in p.parts and ".git" not in p.parts)


@pytest.fixture
def hub(tmp_path):
    h = Hub(tmp_path)
    h.add_config(h.root)
    return h


def _link(link: Path, target: Path):
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)


# ------------------------------------------------------------------ which state folder
@every_tool
def test_old_only(hub, tool):
    hub.add_state(hub.old_state, "OLDMARK")
    hub.new_state.mkdir(parents=True)  # an empty new folder does not hide the old ledger
    hub.assert_reads(tool, "OLDMARK")


@every_tool
def test_new_only(hub, tool):
    hub.add_state(hub.new_state, "NEWMARK")
    hub.old_state.mkdir()
    hub.assert_reads(tool, "NEWMARK")


@every_tool
@pytest.mark.parametrize("identical", [False, True])
def test_separate_ledgers_in_both_places_are_refused(hub, tool, identical):
    hub.add_state(hub.old_state, "OLDMARK")
    hub.add_state(hub.new_state, "OLDMARK" if identical else "NEWMARK")
    hub.assert_refuses(tool, hub.old_state, hub.new_state, "ORCH_STATE_DIR")


@every_tool
@pytest.mark.parametrize("what", ["folder", "file"])
def test_one_ledger_through_a_symlink_is_fine(hub, tool, what):
    hub.add_state(hub.old_state, "OLDMARK")
    if what == "folder":
        _link(hub.new_state, hub.old_state)
    else:
        hub.add_state(hub.new_state, "NEWMARK", ledger=False)  # must be ignored: state stays with the real ledger
        _link(hub.new_state / "ledger.json", hub.old_state / "ledger.json")
    hub.assert_reads(tool, "OLDMARK")


@every_tool
def test_the_variable_settles_a_conflict(hub, tool):
    hub.add_state(hub.old_state, "OLDMARK")
    hub.add_state(hub.new_state, "NEWMARK")
    hub.add_state(hub.home / "mine", "ENVMARK")
    hub.assert_reads(tool, "ENVMARK", env={"ORCH_STATE_DIR": "~/mine"})


@every_tool
def test_an_empty_variable_counts_as_unset(hub, tool):
    hub.add_state(hub.old_state, "OLDMARK")
    hub.assert_reads(tool, "OLDMARK", env={"ORCH_STATE_DIR": "", "ORCH_CONFIG_DIR": ""})


@every_tool
def test_a_relative_variable_is_an_error(hub, tool):
    hub.add_state(hub.old_state, "OLDMARK")
    hub.assert_refuses(tool, "ORCH_STATE_DIR", "relative/state", env={"ORCH_STATE_DIR": "relative/state"})


@every_tool
def test_a_linked_worktree_uses_the_main_checkout(hub, tool):
    wt = hub.worktree()
    hub.add_state(hub.old_state, "OLDMARK")
    hub.add_state(wt / "state", "WTMARK")
    hub.assert_reads(tool, "OLDMARK", root=wt)


@every_tool
def test_git_variables_and_symlinks_do_not_change_the_answer(hub, tool):
    wt = hub.worktree()
    hub.add_state(hub.old_state, "OLDMARK")
    decoy = hub.tmp / "decoy"
    decoy.mkdir()
    git(decoy, "init", "-q")
    hub.add_state(decoy / "state", "WTMARK")
    link = hub.home / "elsewhere" / tool
    _link(link, wt / "bin" / tool)
    env = {"GIT_DIR": str(decoy / ".git"), "GIT_COMMON_DIR": str(decoy / ".git"), "GIT_WORK_TREE": str(decoy)}
    hub.assert_reads(tool, "OLDMARK", script=link, env=env)


@every_tool
def test_a_moved_main_checkout_is_an_error(hub, tool):
    wt = hub.worktree()
    loose = hub.tmp / "loose"
    shutil.copytree(wt, loose)
    (loose / ".git").write_text(f"gitdir: {hub.tmp}/gone/.git/worktrees/task\n")
    hub.assert_refuses(tool, loose, "set ORCH_", root=loose)


@every_tool
def test_a_worktree_of_a_bare_repo_needs_the_variables(hub, tool):
    """There is no main checkout to look in, and guessing could start a second ledger."""
    hub.use_git()
    git(hub.tmp, "clone", "-q", "--bare", str(hub.root), "bare.git")
    wt = hub.tmp / "wt"
    git(hub.tmp / "bare.git", "worktree", "add", "-q", "-b", "task", str(wt))
    hub.assert_refuses(tool, wt, "set ORCH_", root=wt)
    hub.add_state(hub.tmp / "mine", "ENVMARK")
    hub.add_config(hub.tmp / "mine")
    hub.assert_reads(tool, "ENVMARK", root=wt,
                     env={"ORCH_STATE_DIR": str(hub.tmp / "mine"), "ORCH_CONFIG_DIR": str(hub.tmp / "mine")})


BROKEN = {
    "dangling": "is a broken link",
    "dangling folder": "is a broken link",
    "directory": "is not a file",
    "unreadable": "Permission denied",
    "locked folder": "Permission denied",
}


@every_tool
@pytest.mark.parametrize("alone", [True, False])
@pytest.mark.parametrize("bad", BROKEN)
@pytest.mark.parametrize("side", ["old", "new"])
def test_a_broken_ledger_is_an_error_not_missing(hub, tool, side, bad, alone):
    if BROKEN[bad] == "Permission denied" and os.geteuid() == 0:
        pytest.skip("root can read everything")
    broken, good = (hub.old_state, hub.new_state) if side == "old" else (hub.new_state, hub.old_state)
    if not alone:
        hub.add_state(good, "NEWMARK" if side == "old" else "OLDMARK")
    if bad == "dangling folder":
        _link(broken, hub.tmp / "unmounted")
    elif bad == "dangling":
        _link(broken / "ledger.json", hub.tmp / "unmounted")
    else:
        hub.add_state(broken, "WTMARK")
        if bad == "directory":
            (broken / "ledger.json").unlink()
            (broken / "ledger.json").mkdir()
        else:
            (broken / "ledger.json" if bad == "unreadable" else broken).chmod(0)
    try:
        hub.assert_refuses(tool, broken, BROKEN[bad], "ORCH_STATE_DIR")
    finally:
        if BROKEN[bad] == "Permission denied":
            broken.chmod(0o700)
            (broken / "ledger.json").chmod(0o600)


@every_tool
@pytest.mark.parametrize("old_folder", [False, True])
def test_lookups_create_nothing(hub, tool, old_folder):
    if old_folder:
        hub.old_state.mkdir()
    before = hub.snapshot()
    res = hub.look(tool)
    assert "Traceback" not in res.stderr
    assert res.returncode == (4 if tool == "ask-local" else 0), res.stderr  # 4: no handoff thread
    assert hub.snapshot() == before


# ------------------------------------------------------------------ writing
def _fake_claude(hub, step="pass", first="pass"):
    """A worker that runs `first`, reports some tokens, runs `step`, and finishes."""
    fake = hub.tmp / "fake-claude"
    usage = {"input_tokens": 50, "output_tokens": 1}
    fake.write_text(f"#!{sys.executable}\nimport json, os\n{first}\n"
                    f"print(json.dumps({{'type': 'assistant', 'session_id': 'sid-fake', "
                    f"'message': {{'model': 'claude-x', 'usage': {usage!r}, 'content': []}}}}), flush=True)\n{step}\n"
                    "print(json.dumps({'type': 'result', 'session_id': 'sid-fake', 'result': 'WORKER-RESULT'}))\n")
    fake.chmod(0o755)
    return {"ORCH_CLAUDE_BIN": str(fake)}


def _demo_repo(hub, where):
    where.mkdir(parents=True)
    git(where, "init", "-q", "-b", "main")
    git(where, "commit", "-q", "--allow-empty", "-m", "init")


@pytest.mark.parametrize("existing, expected", [(None, "new"), ("old", "old"), ("new", "new"), ("both", "new")])
def test_first_write_goes_to_the_right_folder_and_new_folders_are_private(hub, existing, expected):
    for side, folder in (("old", hub.old_state), ("new", hub.new_state)):
        if existing in (side, "both"):
            folder.mkdir(parents=True)
    _demo_repo(hub, hub.home / "demo")
    hub.add_config(hub.root, "~/demo")
    old_umask = os.umask(0o022)
    try:
        res = hub.run("orch", "spawn", "demo", "s", "--brief", "go", env=_fake_claude(hub))
    finally:
        os.umask(old_umask)
    assert res.returncode == 0, res.stderr
    chosen, other = (hub.old_state, hub.new_state) if expected == "old" else (hub.new_state, hub.old_state)
    assert (chosen / "ledger.json").is_file() and not (other / "ledger.json").exists()
    if existing is None:
        assert stat.S_IMODE(chosen.stat().st_mode) == 0o700
        assert stat.S_IMODE((chosen / "logs").stat().st_mode) == 0o700


def test_ask_local_creates_a_private_folder(hub):
    brief = hub.tmp / "brief.md"
    brief.write_text("hello")
    assert hub.run("ask-local", "--to-chat", str(brief)).returncode == 0
    assert (hub.new_state / "local" / "handoff" / "inbox.md").read_text() == "hello"
    assert stat.S_IMODE(hub.new_state.stat().st_mode) == 0o700
    assert not hub.old_state.exists()


def test_a_run_through_a_linked_ledger_keeps_everything_with_the_real_one(hub):
    _demo_repo(hub, hub.home / "demo")
    hub.add_config(hub.root, "~/demo")
    hub.add_state(hub.old_state, "OLDMARK")
    _link(hub.new_state / "ledger.json", hub.old_state / "ledger.json")
    res = hub.run("orch", "spawn", "demo", "s", "--brief", "go", env=_fake_claude(hub))
    assert res.returncode == 0, res.stderr
    assert (hub.new_state / "ledger.json").is_symlink()
    assert set(json.loads((hub.old_state / "ledger.json").read_text())["tasks"]) == {"OLDMARK-task", "demo-s"}
    assert (hub.old_state / "logs" / "demo-s-turn-1.json").is_file()
    assert sorted(p.name for p in hub.new_state.iterdir()) == ["ledger.json"]


# ------------------------------------------------------------------ config
def _registered(hub, **kw):
    res = hub.run("orch", "status", **kw)
    assert res.returncode == 0, res.stderr
    return res.stdout


def test_config_is_chosen_separately_from_state(tmp_path):
    hub = Hub(tmp_path)
    hub.add_config(hub.new_config, "/from-new")
    hub.add_state(hub.old_state, "OLDMARK")
    out = _registered(hub)
    assert "/from-new" in out and "OLDMARK" in out


@pytest.mark.parametrize("identical", [False, True])
def test_two_repo_lists_are_refused(hub, identical):
    hub.add_config(hub.new_config, "/demo" if identical else "/other")
    hub.assert_refuses("orch", hub.root / "repos.json", hub.new_config / "repos.json", "ORCH_CONFIG_DIR")
    hub.assert_refuses("orch-hud", hub.root / "repos.json", hub.new_config / "repos.json", "ORCH_CONFIG_DIR")
    hub.add_config(hub.home / "mine", "/from-env")
    assert "/from-env" in _registered(hub, env={"ORCH_CONFIG_DIR": "~/mine"})


def test_one_repo_list_through_a_symlink_is_fine(hub):
    _link(hub.new_config / "repos.json", hub.root / "repos.json")
    assert "/demo" in _registered(hub)


@pytest.mark.parametrize("how", ["dangling", "unreadable"])
def test_a_broken_repo_list_is_not_skipped(hub, how):
    if how == "dangling":
        _link(hub.new_config / "repos.json", hub.tmp / "unmounted")
    else:
        hub.add_config(hub.new_config, "/other")
        (hub.new_config / "repos.json").chmod(0)
    hub.assert_refuses("orch", hub.new_config / "repos.json")


def test_missing_repo_list_names_both_places_and_the_example(tmp_path):
    hub = Hub(tmp_path)
    res = hub.run("orch", "status")
    assert res.returncode == 1 and "Traceback" not in res.stderr
    for part in (hub.new_config / "repos.json", hub.root / "repos.example.json", hub.root / "repos.json"):
        assert str(part) in res.stderr
    res = hub.run("orch", "status", env={"ORCH_CONFIG_DIR": str(hub.tmp / "mine")})
    assert str(hub.tmp / "mine" / "repos.json") in res.stderr
    assert str(hub.root / "repos.json") not in res.stderr  # the variable wins, so the old place is not read


@pytest.mark.parametrize("tool", [t for t in TOOLS if t != "focus"])  # focus has no --help
def test_help_works_during_a_conflict(hub, tool):
    hub.add_state(hub.old_state, "OLDMARK")
    hub.add_state(hub.new_state, "NEWMARK")
    hub.add_config(hub.new_config, "/other")
    res = hub.run(tool, "--help")
    assert res.returncode == 0 and tool in res.stdout, res.stderr


# ------------------------------------------------------------------ ~ in a repo path
@pytest.mark.parametrize("external", [True, False])
def test_tilde_path_from_spawn_to_the_review_check(hub, external):
    _demo_repo(hub, hub.home / "demo")
    hub.add_config(hub.root, "~/demo", external_agents=external)
    res = hub.run("orch", "spawn", "demo", "s", "--brief", "go", env=_fake_claude(hub))
    assert res.returncode == 0, res.stderr
    task = json.loads((hub.new_state / "ledger.json").read_text())["tasks"]["demo-s"]
    assert task["repo_path"] == str(hub.home / "demo")
    assert task["worktree"] == str(hub.home / "demo" / ".worktrees" / "s")
    assert str(hub.home / "demo") in _registered(hub)

    res = hub.run("orch", "review", "demo-s", "--reviewer", "cursor", env={"PATH": "/usr/bin:/bin"})
    assert res.returncode == 1
    # Past the permission check, the next thing missing is the reviewer itself.
    assert ("cursor-agent CLI not found" if external else "external_agents is false") in res.stderr


# ------------------------------------------------------------------ the tools' own settings
def test_agentboard_overrides_win_without_looking_further(hub):
    hub.add_state(hub.old_state, "OLDMARK")
    hub.add_state(hub.new_state, "NEWMARK")
    hub.add_state(hub.tmp / "own", "ENVMARK")
    env = {"AGENTBOARD_LEDGER": str(hub.tmp / "own" / "ledger.json"), "AGENTBOARD_LOCAL_ROOT": ""}
    hub.assert_reads("agentboard", "ENVMARK", env=env)


def _models(path: Path, name: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"default": name, "models": {name: {"path": "/none"}}}))


def test_local_model_list_order(hub):
    """LOCAL_LLM_REGISTRY, then the config folder, then the list shipped with the tool's own checkout."""
    wt = hub.worktree()
    _models(hub.root / "local-models.json", "main-shipped")
    _models(wt / "local-models.json", "own-shipped")

    def known(**env):
        return hub.run("ask-local", "-m", "nope", "hi", script=wt / "bin" / "ask-local", env=env).stderr

    assert "known: own-shipped" in known()
    _models(hub.new_config / "local-models.json", "configured")
    assert "known: configured" in known()
    _models(hub.tmp / "mine" / "local-models.json", "from-env-folder")
    assert "known: from-env-folder" in known(ORCH_CONFIG_DIR=str(hub.tmp / "mine"))
    _models(hub.tmp / "models.json", "own-variable")
    assert "known: own-variable" in known(LOCAL_LLM_REGISTRY=str(hub.tmp / "models.json"))
    (hub.new_config / "local-models.json").unlink()
    _link(hub.new_config / "local-models.json", hub.tmp / "unmounted")
    broken = known()
    assert str(hub.new_config / "local-models.json") in broken and "known:" not in broken


# ------------------------------------------------------------------ focus keeps working
def test_focus_status_line_survives_a_conflict(hub):
    hub.add_state(hub.old_state, "OLDMARK")
    hub.add_state(hub.new_state, "NEWMARK")
    bin_dir = hub.tmp / "nobin"  # no tmux, music player or notifications from a test
    bin_dir.mkdir()
    env = {"PATH": str(bin_dir)}
    assert hub.run("focus", "start", "ship", "it", env=env).returncode == 0
    res = hub.run("focus", "tick", env=env)
    assert res.returncode == 0 and "ship it" in res.stdout and "Traceback" not in res.stderr

    res = hub.run("focus", "tokens-refresh", env=env)
    assert res.returncode == 0
    assert len(res.stderr.strip().splitlines()) == 1 and "ORCH_STATE_DIR" in res.stderr
    state = json.loads((hub.home / ".local" / "state" / "focus" / "state.json").read_text())
    assert state["live"]["tokens"] is not None  # counts do not depend on the ledger

    res = hub.run("focus", "recap", "--once", env=env)
    assert res.returncode == 0 and "ORCH_STATE_DIR" in res.stdout and "Focus Day" in res.stdout


# ------------------------------------------------------------------ one real folder
def _write_many(hub, state, names):
    """Start a process that adds one task per name through the real ledger code."""
    code = LOAD + """
for name in sys.argv[2:]:
    mod.mutate_ledger(lambda ledger: ledger["tasks"].__setitem__(name, {"task_id": name}))
"""
    return subprocess.Popen([sys.executable, "-c", code, str(hub.root / "bin" / "orch"), *names],
                            env={**hub.env, "ORCH_STATE_DIR": str(state)}, stderr=subprocess.PIPE, text=True)


def test_writers_through_the_link_and_the_real_path_share_one_lock(hub):
    real, linked = hub.tmp / "real", hub.tmp / "linked"
    real.mkdir()
    (real / "ledger.json").write_text('{"tasks": {}}')
    _link(linked / "ledger.json", real / "ledger.json")
    names = [[f"{side}{i}" for i in range(150)] for side in "ab"]
    procs = [_write_many(hub, folder, n) for folder, n in zip((real, linked), names)]
    for proc in procs:
        assert proc.wait(timeout=60) == 0, proc.stderr.read()
        proc.stderr.close()
    assert set(json.loads((real / "ledger.json").read_text())["tasks"]) == {*names[0], *names[1]}
    assert [p.name for p in linked.iterdir()] == ["ledger.json"] and (linked / "ledger.json").is_symlink()


@every_tool
@pytest.mark.parametrize("through_variable", [True, False])
def test_a_ledger_link_to_another_name_is_refused(hub, tool, through_variable):
    hub.write_ledger(hub.tmp / "backup.json", "OLDMARK")
    _link(hub.new_state / "ledger.json", hub.tmp / "backup.json")
    env = {"ORCH_STATE_DIR": str(hub.new_state)} if through_variable else {}
    hub.assert_refuses(tool, hub.new_state / "ledger.json", hub.tmp / "backup.json", "not called ledger.json", env=env)


@every_tool
def test_hard_linked_ledgers_are_two_files(hub, tool):
    hub.add_state(hub.old_state, "OLDMARK")
    hub.new_state.mkdir(parents=True)
    os.link(hub.old_state / "ledger.json", hub.new_state / "ledger.json")
    hub.assert_refuses(tool, "two separate files", hub.old_state, hub.new_state)


def test_hard_linked_repo_lists_are_two_files(hub):
    hub.new_config.mkdir(parents=True)
    os.link(hub.root / "repos.json", hub.new_config / "repos.json")
    hub.assert_refuses("orch", "two separate files", hub.root / "repos.json", hub.new_config / "repos.json")


def test_json_writes_never_go_through_a_link(hub):
    code = LOAD + "from pathlib import Path\nmod._atomic_write_json(Path(sys.argv[2]), {'new': 1})"
    (hub.tmp / "other.json").write_text("untouched")
    link = hub.tmp / "model_windows.json"
    link.symlink_to(hub.tmp / "other.json")
    subprocess.run([sys.executable, "-c", code, str(hub.root / "bin" / "orch"), str(link)], env=hub.env, check=True)
    assert (hub.tmp / "other.json").read_text() == "untouched"
    assert json.loads(link.read_text()) == {"new": 1}


def test_dots_in_the_variable_leave_no_stray_folder(hub):
    brief = hub.tmp / "brief.md"
    brief.write_text("hello")
    env = {"ORCH_STATE_DIR": str(hub.tmp / "stray" / ".." / "mine")}
    assert hub.run("ask-local", "--to-chat", str(brief), env=env).returncode == 0
    assert (hub.tmp / "mine" / "local" / "handoff" / "inbox.md").is_file() and not (hub.tmp / "stray").exists()


@pytest.fixture
def paths(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "lib"))
    import orch_paths

    return orch_paths


def test_make_private_dir_with_dots(paths, tmp_path):
    paths.make_private_dir(tmp_path / "stray" / ".." / "a" / "b")
    assert (tmp_path / "a" / "b").is_dir() and not (tmp_path / "stray").exists()


# ------------------------------------------------------------------ a ledger that vanishes
@pytest.mark.parametrize("how", ["file gone", "folder moved", "broken link", "working link"])
def test_a_ledger_that_vanishes_is_not_started_again(hub, how):
    _demo_repo(hub, hub.home / "demo")
    hub.add_config(hub.root, "~/demo")
    hub.add_state(hub.new_state, "NEWMARK")
    ledger, away = hub.new_state / "ledger.json", hub.tmp / "away"
    steps = {
        "file gone": f"os.rename({str(ledger)!r}, {str(away)!r})",
        "folder moved": f"os.rename({str(hub.new_state)!r}, {str(away)!r})",
        "broken link": f"os.remove({str(ledger)!r}); os.symlink({str(away)!r}, {str(ledger)!r})",
        "working link": f"os.rename({str(ledger)!r}, {str(away)!r}); os.symlink({str(away)!r}, {str(ledger)!r})",
    }
    # Before the first report: orch saves that one at once, and could put the ledger back.
    env = _fake_claude(hub, first=steps[how])
    res = hub.run("orch", "spawn", "demo", "s", "--brief", "go", env=env)
    assert res.returncode == 1 and "Traceback" not in res.stderr, res.stderr
    assert "WORKER-RESULT" in res.stdout and str(hub.home / "demo" / ".worktrees" / "s") in res.stdout
    assert "not recorded" in res.stderr and str(ledger) in res.stderr and "sid-fake" in res.stderr
    assert not ledger.is_file() or ledger.is_symlink()
    saved = away / "ledger.json" if how == "folder moved" else away
    if how != "broken link":
        assert "NEWMARK-task" in json.loads(saved.read_text())["tasks"]


def test_two_first_spawns_at_once_both_count(hub):
    _demo_repo(hub, hub.home / "demo")
    hub.add_config(hub.root, "~/demo")
    procs = [subprocess.Popen([sys.executable, str(hub.root / "bin" / "orch"), "spawn", "demo", s, "--brief", "go"],
                              env={**hub.env, **_fake_claude(hub)}, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
             for s in ("one", "two")]
    for proc in procs:
        err = proc.communicate(timeout=60)[1]
        assert proc.returncode == 0, err
    tasks = json.loads((hub.new_state / "ledger.json").read_text())["tasks"]
    assert {k: t["status"] for k, t in tasks.items()} == {"demo-one": "in_review", "demo-two": "in_review"}


def test_relay_handoff_goes_to_the_state_folder(hub):
    _demo_repo(hub, hub.home / "demo")
    hub.add_config(hub.root, "~/demo")
    hub.add_state(hub.old_state, "OLDMARK")
    hub.new_state.mkdir(parents=True)
    res = hub.run("orch", "spawn", "demo", "s", "--brief", "go", "--context-budget-tokens", "10", "--max-relays", "0",
                  env=_fake_claude(hub))
    assert res.returncode == 0 and "PAUSED_CTX" in res.stdout, res.stderr
    assert (hub.old_state / "handoffs" / "demo-s-relay-1.md").is_file()
    assert list(hub.new_state.iterdir()) == []


# ------------------------------------------------------------------ git data
def _damage(hub, wt, how):
    git_dir = hub.root / ".git" / "worktrees" / "task"
    common = git_dir / "commondir"
    if how == "no gitdir prefix":
        (wt / ".git").write_text(f"{git_dir}\n")
    elif how == "no target":
        (wt / ".git").write_text("gitdir: \n")
    elif how == "fifo":
        (wt / ".git").unlink()
        os.mkfifo(wt / ".git")
    elif how == "git dir is a file":
        (hub.tmp / "file").write_text("")
        (wt / ".git").write_text(f"gitdir: {hub.tmp}/file\n")
    elif how == "commondir is a file":
        (hub.tmp / ".git").write_text("")
        common.write_text(f"{hub.tmp}/.git\n")
    else:
        common.unlink()
        if how == "empty commondir":
            common.write_text("\n")
        elif how == "broken commondir":
            common.symlink_to(hub.tmp / "gone")
        elif how == "no commondir, no gitdir":
            (git_dir / "gitdir").unlink()
        elif how == "no commondir, moved git dir":
            shutil.copytree(git_dir, hub.tmp / "elsewhere")
            (wt / ".git").write_text(f"gitdir: {hub.tmp}/elsewhere\n")


@pytest.mark.parametrize("how", ["no gitdir prefix", "no target", "fifo", "git dir is a file", "commondir is a file",
                                 "empty commondir", "broken commondir", "no commondir", "no commondir, no gitdir",
                                 "no commondir, moved git dir"])
def test_damaged_worktree_data_is_an_error(hub, how):
    wt = hub.worktree()
    hub.add_state(hub.old_state, "OLDMARK")
    hub.add_config(wt)
    hub.add_state(wt / "state", "WTMARK")
    _damage(hub, wt, how)
    hub.assert_refuses("orch", "main checkout", wt, root=wt)


def test_a_bare_repo_named_dot_git_has_no_main_checkout(hub):
    hub.use_git()
    (hub.tmp / "proj").mkdir()
    git(hub.tmp, "clone", "-q", "--bare", str(hub.root), "proj/.git")
    wt = hub.tmp / "proj" / "wt"
    git(hub.tmp / "proj" / ".git", "worktree", "add", "-q", "-b", "task", str(wt))
    hub.assert_refuses("orch", "main checkout", wt, root=wt)


def test_a_separate_git_dir_or_submodule_is_its_own_checkout(hub):
    git(hub.root, "init", "-q", "--separate-git-dir", str(hub.tmp / "separate"))
    hub.add_state(hub.old_state, "OLDMARK")
    hub.assert_reads("orch", "OLDMARK")
    inner = hub.tmp / "modules" / "worktrees" / "hub"  # a submodule that lives in a folder called worktrees
    inner.parent.mkdir(parents=True)
    (hub.tmp / "separate").rename(inner)
    (hub.root / ".git").write_text("gitdir: ../modules/worktrees/hub\n")
    hub.assert_reads("orch", "OLDMARK")


# ------------------------------------------------------------------ HOME, races and the tools' settings
@pytest.mark.parametrize("home", ["", "relative"])
def test_an_unusable_home_is_an_error_everywhere(hub, home):
    good = {"ORCH_CONFIG_DIR": str(hub.root), "ORCH_STATE_DIR": str(hub.tmp / "mine")}
    hub.assert_refuses("orch", "HOME", env={"HOME": home})
    hub.assert_refuses("orch", "HOME", env={**good, "HOME": home, "ORCH_STATE_DIR": "~/mine"})
    hub.add_config(hub.root, "~/demo")
    hub.assert_refuses("orch", "HOME", "~/demo", env={**good, "HOME": home})
    hub.add_config(hub.root, "/demo")
    assert "/demo" in _registered(hub, env={**good, "HOME": home})  # no ~ anywhere: nothing to refuse


def test_any_lookup_failure_is_a_path_error(paths, monkeypatch):
    for name in ("ORCH_CONFIG_DIR", "ORCH_STATE_DIR"):
        monkeypatch.delenv(name)
    for error in (FileNotFoundError(2, "vanished", "/x"), RuntimeError("loop"), ValueError("bad")):
        def fail(*args, error=error):
            raise error

        monkeypatch.setattr(paths, "_is_file", fail)
        for lookup in (paths.config_dir, paths.state_dir, paths.local_models_file):
            with pytest.raises(paths.PathError):
                lookup()


def test_help_survives_a_file_that_vanishes_during_the_lookup(hub):
    hub.add_state(hub.old_state, "OLDMARK")
    _link(hub.new_state, hub.old_state)
    code = "import os, sys\ndef gone(*a): raise FileNotFoundError(2, 'vanished', '/x')\nos.path.samefile = gone\n"
    code += LOAD + "sys.argv[1:] = [sys.argv[2]]\nmod.main()"
    for arg, expected in (("--help", 0), ("status", 1)):
        res = subprocess.run([sys.executable, "-c", code, str(hub.root / "bin" / "orch"), arg], env=hub.env,
                             capture_output=True, text=True)
        assert res.returncode == expected and "Traceback" not in res.stderr, res.stderr


def test_the_tools_own_settings_expand_the_home_folder(hub):
    hub.add_state(hub.old_state, "OLDMARK")
    hub.add_state(hub.home / "own", "ENVMARK")
    env = {"AGENTBOARD_LEDGER": "~/own/ledger.json", "AGENTBOARD_LOCAL_ROOT": "~/own/local"}
    hub.assert_reads("agentboard", "ENVMARK", env=env)
    assert "ENVMARK-run" in hub.look("agentboard", env=env).stdout
    hub.assert_reads("focus", "ENVMARK", env=env)
    _models(hub.home / "models.json", "own-variable")
    res = hub.run("ask-local", "-m", "nope", "hi", env={"LOCAL_LLM_REGISTRY": "~/models.json"})
    assert "known: own-variable" in res.stderr
    hub.assert_refuses("agentboard", "HOME", env={**env, "HOME": ""})
    res = hub.run("ask-local", "-m", "nope", "hi", env={"LOCAL_LLM_REGISTRY": "", "HOME": str(hub.home)})
    assert "known:" in res.stderr and "own-variable" not in res.stderr


@pytest.mark.parametrize("locked", ["state folder", "its parent"])
def test_a_state_folder_that_cannot_be_written_is_one_line(hub, locked):
    if os.geteuid() == 0:
        pytest.skip("root can write everywhere")
    _demo_repo(hub, hub.home / "demo")
    hub.add_config(hub.root, "~/demo")
    _models(hub.new_config / "local-models.json", "m")
    folder = hub.tmp / "locked"
    folder.mkdir()
    brief = hub.tmp / "brief.md"
    brief.write_text("hello")
    folder.chmod(0o500)
    env = {"ORCH_STATE_DIR": str(folder if locked == "state folder" else folder / "state"), "LOCAL_LLM_PORT": "9"}
    try:
        for code, tool, *args in ((3, "ask-local", "--to-chat", str(brief)), (3, "ask-local", "hi"),
                                  (3, "ask-local", "--start"), (3, "ask-local", "--chat"),
                                  (1, "orch", "spawn", "demo", "s", "--brief", "go")):
            res = hub.run(tool, *args, env=env)
            if args != ["--start"]:  # the missing model file may be reported first
                assert str(folder) in res.stderr, (args, res.stderr)
            assert res.returncode == code and "Traceback" not in res.stderr + res.stdout, (args, res.stderr)
            assert len(res.stderr.strip().splitlines()) == 1, (args, res.stderr)
        for tool in ("orch-hud", "agentboard", "focus"):  # they only read
            assert hub.look(tool, env=env).returncode == 0
    finally:
        folder.chmod(0o700)
    assert not (hub.home / "demo" / ".worktrees").exists()


# ------------------------------------------------------------------ every orch command during a conflict
COMMANDS = {
    "status": [], "spawn": ["demo", "x", "--brief", "go"], "bg": ["demo", "hi", "--name", "t"],
    "resume": ["OLDMARK-task", "--feedback", "more"], "diff": ["OLDMARK-task"], "review": ["OLDMARK-task"],
    "merge": ["OLDMARK-task"], "cleanup": ["OLDMARK-task"], "hud": [],
}


def _recorded_programs(hub):
    """A PATH where every outside program only notes that it was started."""
    log, bin_dir = hub.tmp / "started", hub.tmp / "fakebin"
    bin_dir.mkdir()
    for name in ("git", "gh", "claude", "codex", "cursor-agent", "uv"):
        (bin_dir / name).write_text(f'#!/bin/sh\necho {name} >> "{log}"\n')
        (bin_dir / name).chmod(0o755)
    return log, {"PATH": str(bin_dir)}


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("kind", ["config", "state"])
def test_every_command_refuses_during_a_conflict(hub, command, kind):
    log, env = _recorded_programs(hub)
    hub.add_config(hub.root, hub.tmp)
    hub.add_state(hub.old_state, "OLDMARK")
    before = hub.snapshot()
    if command != "status":
        hub.run("orch", command, *COMMANDS[command], env=env)
        assert log.exists()  # without a conflict these arguments do start something
        log.unlink()
        for path in set(hub.snapshot()) - set(before):
            if os.path.isdir(path):
                shutil.rmtree(path)
            elif os.path.exists(path):
                os.remove(path)
        hub.add_state(hub.old_state, "OLDMARK")
    if kind == "config":
        hub.add_config(hub.new_config, "/other")
    else:
        hub.add_state(hub.new_state, "NEWMARK")
    before = hub.snapshot()
    ledger = (hub.old_state / "ledger.json").read_bytes()
    res = hub.run("orch", command, *COMMANDS[command], env=env)
    assert res.returncode == 1 and res.stdout == ""
    assert len(res.stderr.strip().splitlines()) == 1 and f"ORCH_{kind.upper()}_DIR" in res.stderr
    assert hub.snapshot() == before and (hub.old_state / "ledger.json").read_bytes() == ledger


def test_the_command_list_above_is_complete(hub):
    usage = hub.run("orch", "--help").stdout
    assert set(usage.split("{")[1].split("}")[0].split(",")) == set(COMMANDS)


def test_hud_shows_a_worker_spawned_from_a_tilde_path(hub):
    _demo_repo(hub, hub.home / "demo")
    hub.add_config(hub.root, "~/demo")
    assert hub.run("orch", "spawn", "demo", "s", "--brief", "go", env=_fake_claude(hub)).returncode == 0
    assert str(hub.home / "demo" / ".worktrees" / "s") in hub.look("orch-hud").stdout


# ------------------------------------------------------------------ the guard in conftest.py
def test_the_guard_blocks_the_real_files(hub):
    import conftest

    assert conftest.REAL_HOME != os.path.realpath(os.environ["HOME"])
    assert "orch-tests-" not in conftest.REAL_HOME  # the temp home, which an xdist worker inherits as HOME
    for path in conftest.PROTECTED:
        with pytest.raises(RuntimeError, match="real orchestrator files"):
            open(os.path.join(path, "x"))
    real_tool = [sys.executable, str(ROOT / "bin" / "orch"), "--help"]
    with pytest.raises(RuntimeError, match="without ORCH_CONFIG_DIR"):
        subprocess.run(real_tool, env=hub.env)
    for var in ("HOME", "ORCH_CONFIG_DIR", "ORCH_STATE_DIR"):
        for value in (conftest.REAL_HOME, conftest.PROTECTED[1]):
            with pytest.raises(RuntimeError, match=f"real folder in {var}"):
                subprocess.run(real_tool, env={**os.environ, var: value})
    unsafe = {**os.environ, "ORCH_STATE_DIR": ""}
    for args in ({"args": ["bin/orch"], "cwd": ROOT}, {"args": ["x"], "executable": str(ROOT / "bin" / "orch")},
                 {"args": "true; bin/orch --help", "shell": True, "cwd": ROOT}):
        with pytest.raises(RuntimeError, match="without ORCH_STATE_DIR"):
            subprocess.run(**args, env=unsafe)


def test_the_guard_follows_links_handles_and_relative_names(hub, monkeypatch):
    import conftest

    real = hub.tmp / "real"
    real.mkdir()
    monkeypatch.setattr(conftest, "PROTECTED", (str(real),))
    (hub.tmp / "link").symlink_to("real")
    monkeypatch.chdir(hub.tmp)
    handle = os.open(hub.tmp, os.O_RDONLY)
    try:
        for touch in (lambda: open("real/x", "w"), lambda: open("link/x", "w"), lambda: os.mkdir("real/x", dir_fd=handle),
                      lambda: os.rename("link", "real/x"), lambda: os.open("real/x", os.O_WRONLY | os.O_CREAT)):
            with pytest.raises(RuntimeError, match="real orchestrator files"):
                touch()
    finally:
        os.close(handle)


def test_the_guard_finds_the_checkout_in_a_submodule(tmp_path):
    import conftest

    (tmp_path / "modules" / "hub").mkdir(parents=True)
    (tmp_path / "hub").mkdir()
    (tmp_path / "hub" / ".git").write_text("gitdir: ../modules/hub\n")
    assert conftest._real_checkout(tmp_path / "hub") == tmp_path / "hub"
