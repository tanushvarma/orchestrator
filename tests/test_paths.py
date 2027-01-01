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
print([e.uid for e in mod.discover_claude_workers()])
"""
ASK_FOCUS = LOAD + """
path, problem = mod.orch_ledger()
if problem:
    sys.exit(problem)
print(open(path).read() if path and __import__("os").path.exists(path) else "")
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
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("ORCH_", "AGENTBOARD_", "LOCAL_LLM_", "GIT_"))}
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

    def add_state(self, folder: Path, marker: str):
        (folder / "local" / "handoff").mkdir(parents=True)
        (folder / "local" / "handoff" / "thread").write_text("t")
        (folder / "local" / "handoff" / "last_reply.md").write_text(marker)
        task = {"task_id": marker, "repo": "demo", "status": "in_review", "session_id": "sid-1", "branch": "b"}
        (folder / "ledger.json").write_text(json.dumps({"tasks": {marker: task}}))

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
        assert marker in res.stdout, res.stdout + res.stderr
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
        shutil.copytree(hub.old_state / "local", hub.new_state / "local")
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


@every_tool
@pytest.mark.parametrize("bad", ["dangling", "dangling folder", "unreadable", "locked folder", "directory"])
@pytest.mark.parametrize("side", ["old", "new"])
def test_a_broken_ledger_is_an_error_not_missing(hub, tool, side, bad):
    if os.geteuid() == 0:
        pytest.skip("root can read everything")
    broken, good = (hub.old_state, hub.new_state) if side == "old" else (hub.new_state, hub.old_state)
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
        hub.assert_refuses(tool, broken)
    finally:
        if not broken.is_symlink():
            broken.chmod(0o700)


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
def _fake_claude(hub):
    fake = hub.tmp / "fake-claude"
    fake.write_text(f"#!{sys.executable}\nimport json\n"
                    'print(json.dumps({"type": "result", "session_id": "s", "result": "done"}))\n')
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


def test_writing_through_a_linked_ledger_keeps_the_link(hub):
    """Replacing the link with a file would leave two ledgers, and every later run would refuse."""
    _demo_repo(hub, hub.home / "demo")
    hub.add_config(hub.root, "~/demo")
    hub.add_state(hub.old_state, "OLDMARK")
    _link(hub.new_state / "ledger.json", hub.old_state / "ledger.json")
    res = hub.run("orch", "spawn", "demo", "s", "--brief", "go", env=_fake_claude(hub))
    assert res.returncode == 0, res.stderr
    assert (hub.new_state / "ledger.json").is_symlink()
    assert set(json.loads((hub.old_state / "ledger.json").read_text())["tasks"]) == {"OLDMARK", "demo-s"}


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


# ------------------------------------------------------------------ the guard in conftest.py
def test_the_guard_blocks_the_real_files(hub):
    import conftest

    for path in conftest.PROTECTED:
        with pytest.raises(RuntimeError, match="real orchestrator files"):
            open(os.path.join(path, "x"))
    real_tool = [sys.executable, str(ROOT / "bin" / "orch"), "--help"]
    with pytest.raises(RuntimeError, match="without temp folders"):
        subprocess.run(real_tool, env=hub.env)
    with pytest.raises(RuntimeError, match="real HOME"):
        subprocess.run(real_tool, env={**os.environ, "HOME": conftest.REAL_HOME})
