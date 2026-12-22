"""Issue #6: every ledger writer goes through the locked read-modify-write.

All tests use a temp ledger; the real state/ledger.json is never touched.
"""

import argparse
import importlib.util
import json
import sys
import threading
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import SimpleNamespace

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"


def _load(name, fname):
    loader = SourceFileLoader(name, str(BIN / fname))
    spec = importlib.util.spec_from_file_location(name, str(BIN / fname), loader=loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


orch = _load("orch_ledger_lock_mod", "orch")


def _task(tmp_path: Path, task_id: str, **extra) -> dict:
    wt = tmp_path / "wt" / task_id
    wt.mkdir(parents=True, exist_ok=True)
    rec = {
        "task_id": task_id,
        "repo": "demo",
        "repo_path": str(tmp_path / "repo"),
        "worktree": str(wt),
        "branch": f"orch/{task_id}",
        "base_branch": "main",
        "brief": "do it",
        "status": "in_review",
        "session_id": f"sid-{task_id}",
        "turns": 1,
        "relays": 0,
        "needs_reset": False,
        "total_cost_usd": 0.0,
        "last_log": None,
        "last_handoff": None,
    }
    rec.update(extra)
    return rec


@pytest.fixture
def env(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    ledger_file = state / "ledger.json"
    monkeypatch.setattr(orch, "STATE_DIR", state)
    monkeypatch.setattr(orch, "LEDGER_FILE", ledger_file)
    monkeypatch.setattr(orch, "LEDGER_LOCK_FILE", state / "ledger.lock")
    monkeypatch.setattr(orch, "LOGS_DIR", state / "logs")
    monkeypatch.setattr(orch, "HANDOFFS_DIR", state / "handoffs")
    monkeypatch.setattr(orch, "MODEL_WINDOWS_FILE", state / "model_windows.json")
    monkeypatch.setattr(orch, "load_config", lambda: {"repos": {"demo": {"path": str(tmp_path / "repo")}}})
    monkeypatch.setattr(orch, "_close_worker_tmux_window", lambda task_id: None)
    (tmp_path / "repo").mkdir()

    def write(ledger):
        ledger_file.write_text(json.dumps(ledger))

    def read():
        return json.loads(ledger_file.read_text())

    return SimpleNamespace(tmp=tmp_path, file=ledger_file, write=write, read=read)


def _resume_args(task_id: str) -> argparse.Namespace:
    return argparse.Namespace(
        task_id=task_id,
        feedback="fix it",
        force_fresh=False,
        max_relays=None,
        agent=None,
        model=None,
        allowed_tools=None,
    )


def _payload(task_id: str, turn: int) -> dict:
    return {
        "result": f"done {task_id}",
        "session_id": f"sid-{task_id}-t{turn}",
        "total_cost_usd": 0.5,
        "_log_path": f"/logs/{task_id}.{turn}.json",
        "_returncode": 0,
        "_live_context_tokens": 1000,
        "_context_window": 200_000,
    }


def _install_worker(monkeypatch, during):
    """Stub run_claude_worker: emit a live update, run `during(task_id, on_live)`, then finish."""

    def fake_worker(**kw):
        task_id = kw["task_id"]
        on_live = kw["on_live_update"]
        on_live({"last_context_tokens": 500, "last_context_pct": 0.25, "context_window_tokens": 200_000})
        during(task_id, on_live)
        return _payload(task_id, kw["turn"])

    monkeypatch.setattr(orch, "run_claude_worker", fake_worker)


def _run_threads(targets):
    errors = []

    def wrap(fn):
        def inner():
            try:
                fn()
            except BaseException as e:  # noqa: BLE001
                errors.append(e)

        return inner

    threads = [threading.Thread(target=wrap(t)) for t in targets]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "worker thread hung"
    assert not errors, errors


def test_overlapping_workers_each_keep_their_final_fields(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a"), "b": _task(env.tmp, "b")}})
    barrier = threading.Barrier(2, timeout=10)
    order = {"a": threading.Event()}

    def during(task_id, on_live):
        barrier.wait()  # both workers are mid-run with their snapshots loaded
        if task_id == "b":
            order["a"].wait(timeout=10)  # b finishes last, after a has saved its final state

    def fake_worker(**kw):
        task_id = kw["task_id"]
        kw["on_live_update"]({"last_context_tokens": 500, "last_context_pct": 0.25})
        during(task_id, kw["on_live_update"])
        return _payload(task_id, kw["turn"])

    monkeypatch.setattr(orch, "run_claude_worker", fake_worker)

    def run_a():
        orch.cmd_resume(_resume_args("a"))
        order["a"].set()

    _run_threads([run_a, lambda: orch.cmd_resume(_resume_args("b"))])

    tasks = env.read()["tasks"]
    for tid in ("a", "b"):
        assert tasks[tid]["turns"] == 2, (tid, tasks[tid])
        assert tasks[tid]["session_id"] == f"sid-{tid}-t2"
        assert tasks[tid]["status"] == "in_review"
        assert tasks[tid]["last_log"] == f"/logs/{tid}.2.json"


def test_worker_run_keeps_task_added_meanwhile(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a")}})

    def during(task_id, on_live):
        with orch._ledger_lock():
            ledger = orch.load_ledger()
            ledger["tasks"]["novartis-core"] = _task(env.tmp, "novartis-core", status="running")
            orch.save_ledger(ledger)
        on_live({"last_context_tokens": 800, "last_context_pct": 0.4})

    _install_worker(monkeypatch, during)
    orch.cmd_resume(_resume_args("a"))

    tasks = env.read()["tasks"]
    assert tasks["novartis-core"]["status"] == "running"
    assert tasks["a"]["turns"] == 2


def test_live_update_preserves_concurrent_review_count(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a", review_count=1)}})

    def during(task_id, on_live):
        assert orch.reserve_review_num(task_id) == 2
        orch.update_task_fields(task_id, {"review_count": 2, "pr_url": "https://example.test/pr/1"})
        on_live({"last_context_tokens": 900, "last_context_pct": 0.45})
        rec = env.read()["tasks"][task_id]
        assert rec["review_count"] == 2
        assert rec["last_context_tokens"] == 900

    _install_worker(monkeypatch, during)
    orch.cmd_resume(_resume_args("a"))

    rec = env.read()["tasks"]["a"]
    assert rec["review_count"] == 2
    assert rec["review_reserved"] == 2
    assert rec["pr_url"] == "https://example.test/pr/1"
    assert rec["turns"] == 2


def test_running_worker_reinserts_erased_record(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a"), "other": _task(env.tmp, "other")}})

    def during(task_id, on_live):
        # A process on the old code saves a snapshot without this task.
        ledger = orch.load_ledger()
        del ledger["tasks"][task_id]
        orch.save_ledger(ledger)
        on_live({"last_context_tokens": 700, "last_context_pct": 0.35})
        rec = env.read()["tasks"].get(task_id)
        assert rec is not None
        assert rec["status"] == "running"
        assert rec["branch"] == f"orch/{task_id}"
        assert rec["worktree"]
        assert rec["last_context_tokens"] == 700

    _install_worker(monkeypatch, during)
    orch.cmd_resume(_resume_args("a"))

    tasks = env.read()["tasks"]
    assert tasks["a"]["status"] == "in_review"
    assert tasks["a"]["turns"] == 2
    assert "other" in tasks


@pytest.mark.parametrize("terminal", ["cleaned", "merged"])
def test_late_worker_update_does_not_revive_terminal_task(env, monkeypatch, terminal):
    env.write({"tasks": {"a": _task(env.tmp, "a")}})

    def during(task_id, on_live):
        orch.update_task_fields(task_id, {"status": terminal})
        on_live({"last_context_tokens": 600, "last_context_pct": 0.3})
        assert env.read()["tasks"][task_id]["status"] == terminal

    _install_worker(monkeypatch, during)
    orch.cmd_resume(_resume_args("a"))

    assert env.read()["tasks"]["a"]["status"] == terminal


def _fake_run_factory(hook=None, fail_on=None):
    calls = []

    def fake_run(cmd, cwd=None, check=True, capture=True):
        calls.append(cmd)
        if hook:
            hook(cmd)
        rc = 1 if fail_on and cmd[: len(fail_on)] == fail_on else 0
        out = ""
        if cmd[:3] == ["gh", "pr", "create"]:
            out = "https://example.test/pr/7\n"
        return SimpleNamespace(stdout=out, stderr="boom" if rc else "", returncode=rc)

    return fake_run, calls


@pytest.mark.parametrize("open_only", [False, True])
def test_merge_preserves_concurrent_changes(env, monkeypatch, open_only):
    env.write({"tasks": {"a": _task(env.tmp, "a", review_count=1), "b": _task(env.tmp, "b")}})

    def hook(cmd):
        if cmd[:3] == ["gh", "pr", "create"]:
            orch.update_task_fields("b", {"turns": 9, "status": "running"})
            orch.update_task_fields("a", {"review_count": 3})

    fake_run, _ = _fake_run_factory(hook)
    monkeypatch.setattr(orch, "run", fake_run)
    orch.cmd_merge(argparse.Namespace(task_id="a", open=open_only, title=None, body=None))

    tasks = env.read()["tasks"]
    assert tasks["b"]["turns"] == 9
    assert tasks["b"]["status"] == "running"
    assert tasks["a"]["review_count"] == 3
    assert tasks["a"]["pr_url"] == "https://example.test/pr/7"
    assert tasks["a"]["status"] == ("pr_open" if open_only else "merged")


def test_merge_records_cleanup_leftovers(env, monkeypatch, capsys):
    env.write({"tasks": {"a": _task(env.tmp, "a")}})
    fake_run, _ = _fake_run_factory(fail_on=["git", "branch", "-D"])
    monkeypatch.setattr(orch, "run", fake_run)
    orch.cmd_merge(argparse.Namespace(task_id="a", open=False, title=None, body=None))
    rec = env.read()["tasks"]["a"]
    assert rec["status"] == "merged"
    assert rec["cleanup_leftovers"] == ["local branch orch/a"]
    assert "Cleanup incomplete" in capsys.readouterr().out


def test_cleanup_preserves_concurrent_changes(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a"), "b": _task(env.tmp, "b")}})

    def hook(cmd):
        if cmd[:3] == ["git", "branch", "-D"]:
            orch.update_task_fields("b", {"turns": 5})
            orch.update_task_fields("a", {"review_count": 4})

    fake_run, _ = _fake_run_factory(hook)
    monkeypatch.setattr(orch, "run", fake_run)
    orch.cmd_cleanup(argparse.Namespace(task_id="a"))

    tasks = env.read()["tasks"]
    assert tasks["b"]["turns"] == 5
    assert tasks["a"]["review_count"] == 4
    assert tasks["a"]["status"] == "cleaned"


def _spawn_args(slug="s1") -> argparse.Namespace:
    return argparse.Namespace(
        repo="demo",
        slug=slug,
        brief="build it",
        issue=None,
        agent=None,
        model=None,
        base=None,
        allowed_tools=None,
        context_budget_tokens=None,
        max_relays=None,
    )


def test_spawn_failed_worktree_leaves_no_stale_record(env, monkeypatch):
    env.write({"tasks": {"b": _task(env.tmp, "b")}})

    def hook(cmd):
        if cmd[:3] == ["git", "worktree", "add"]:
            # Someone else writes meanwhile; their change must survive the rollback.
            orch.update_task_fields("b", {"turns": 4})

    fake_run, _ = _fake_run_factory(hook, fail_on=["git", "worktree", "add"])
    monkeypatch.setattr(orch, "run", fake_run)
    with pytest.raises(SystemExit) as exc:
        orch.cmd_spawn(_spawn_args())
    assert "Failed to create worktree" in str(exc.value)

    tasks = env.read()["tasks"]
    assert "demo-s1" not in tasks
    assert tasks["b"]["turns"] == 4


def test_spawn_failed_worktree_restores_replaced_terminal_record(env, monkeypatch):
    old = _task(env.tmp, "demo-s1", status="cleaned", turns=3, pr_url="https://example.test/pr/1")
    env.write({"tasks": {"demo-s1": old}})
    fake_run, _ = _fake_run_factory(fail_on=["git", "worktree", "add"])
    monkeypatch.setattr(orch, "run", fake_run)
    with pytest.raises(SystemExit):
        orch.cmd_spawn(_spawn_args())
    assert env.read()["tasks"]["demo-s1"] == old


def test_spawn_existing_worktree_path_leaves_no_stale_record(env, monkeypatch):
    env.write({"tasks": {}})
    (env.tmp / "repo" / ".worktrees" / "s1").mkdir(parents=True)
    fake_run, _ = _fake_run_factory()
    monkeypatch.setattr(orch, "run", fake_run)
    with pytest.raises(SystemExit) as exc:
        orch.cmd_spawn(_spawn_args())
    assert "Worktree path already exists" in str(exc.value)
    assert "demo-s1" not in env.read()["tasks"]


def test_two_spawns_of_same_slug_cannot_both_pass(env, monkeypatch):
    env.write({"tasks": {}})
    second: dict = {}

    def hook(cmd):
        if cmd[:3] == ["git", "worktree", "add"] and not second:
            # A second spawn of the same slug runs while the first creates its worktree.
            second["started"] = True
            second["exc"] = None
            try:
                orch.cmd_spawn(_spawn_args())
            except SystemExit as e:
                second["exc"] = e

    fake_run, _ = _fake_run_factory(hook)
    monkeypatch.setattr(orch, "run", fake_run)
    _install_worker(monkeypatch, lambda task_id, on_live: None)
    orch.cmd_spawn(_spawn_args())

    assert second["exc"] is not None
    assert "Active task 'demo-s1' already exists" in str(second["exc"])
    rec = env.read()["tasks"]["demo-s1"]
    assert rec["status"] == "in_review"
    assert rec["session_id"] == "sid-demo-s1-t1"


def test_spawn_records_task_and_worker_fields(env, monkeypatch):
    env.write({"tasks": {"b": _task(env.tmp, "b")}})
    fake_run, _ = _fake_run_factory()
    monkeypatch.setattr(orch, "run", fake_run)

    def during(task_id, on_live):
        rec = env.read()["tasks"][task_id]
        assert rec["status"] == "running"
        assert rec["brief"] == "build it"
        orch.update_task_fields("b", {"turns": 6})

    _install_worker(monkeypatch, during)
    orch.cmd_spawn(_spawn_args())

    tasks = env.read()["tasks"]
    assert tasks["b"]["turns"] == 6
    rec = tasks["demo-s1"]
    assert rec["status"] == "in_review"
    assert rec["turns"] == 1
    assert rec["total_cost_usd"] == 0.5
    assert rec["last_log"] == "/logs/demo-s1.1.json"
