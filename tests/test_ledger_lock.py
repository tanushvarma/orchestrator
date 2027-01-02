"""Issue #6: every ledger writer goes through the locked read-modify-write.

All tests use a temp ledger; the real state/ledger.json is never touched.
"""

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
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

    threads = [threading.Thread(target=wrap(t), name=f"t{i}") for i, t in enumerate(targets)]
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
            ledger["tasks"]["demo-core"] = _task(env.tmp, "demo-core", status="running")
            orch.save_ledger(ledger)
        on_live({"last_context_tokens": 800, "last_context_pct": 0.4})

    _install_worker(monkeypatch, during)
    orch.cmd_resume(_resume_args("a"))

    tasks = env.read()["tasks"]
    assert tasks["demo-core"]["status"] == "running"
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


# --- follow-up: identity, revival, rollback, real contention -------------------------


def test_lock_serializes_writers_paused_between_load_and_save(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a"), "b": _task(env.tmp, "b")}})
    real_load = orch.load_ledger
    a_loaded, b_done = threading.Event(), threading.Event()

    def paused_load():
        data = real_load()
        if threading.current_thread().name == "t0":
            a_loaded.set()
            b_done.wait(timeout=0.5)  # under the lock b cannot write meanwhile
        return data

    monkeypatch.setattr(orch, "load_ledger", paused_load)

    def writer_b():
        a_loaded.wait(timeout=5)
        orch.update_task_fields("b", {"review_count": 3})
        b_done.set()

    _run_threads([lambda: orch.update_task_fields("a", {"turns": 7}), writer_b])

    tasks = env.read()["tasks"]
    assert tasks["a"]["turns"] == 7
    assert tasks["b"]["review_count"] == 3


def test_same_slug_spawns_racing_at_the_check_exactly_one_wins(env, monkeypatch):
    env.write({"tasks": {}})
    real_load = orch.load_ledger
    cond = threading.Condition()
    loads = {"t0": 0, "t1": 0}
    done: set = set()

    def synced_load():
        # Each load waits (briefly) for the other spawn to reach the same load, so
        # both read the ledger together wherever the lock does not keep them apart.
        data = real_load()
        me = threading.current_thread().name
        if me in loads:
            other = "t1" if me == "t0" else "t0"
            with cond:
                loads[me] += 1
                cond.notify_all()
                cond.wait_for(lambda: loads[other] >= loads[me] or other in done, timeout=0.3)
        return data

    monkeypatch.setattr(orch, "load_ledger", synced_load)
    fake_run, _ = _fake_run_factory()
    monkeypatch.setattr(orch, "run", fake_run)
    _install_worker(monkeypatch, lambda task_id, on_live: None)
    exits: list = []

    def spawn():
        try:
            orch.cmd_spawn(_spawn_args())
        except SystemExit as e:
            exits.append(str(e))
        finally:
            with cond:
                done.add(threading.current_thread().name)
                cond.notify_all()

    _run_threads([spawn, spawn])

    assert len(exits) == 1, exits
    assert "Active task 'demo-s1' already exists" in exits[0]
    assert env.read()["tasks"]["demo-s1"]["status"] == "in_review"


FAKE_WORKER = """#!{python}
import json, sys, time
def out(obj):
    print(json.dumps(obj), flush=True)
out({{"type": "system", "subtype": "init", "session_id": "sid-fake", "model": "fake-model"}})
for i in range(3):
    time.sleep(0.15)
    out({{"type": "assistant", "message": {{"model": "fake-model", "usage": {{"input_tokens": 1000 * (i + 1)}}}}}})
out({{"type": "result", "result": "done", "session_id": "sid-fake", "total_cost_usd": 0.1, "is_error": False}})
"""


def test_overlapping_spawn_processes_keep_every_record(tmp_path):
    hub = tmp_path / "hub"
    (hub / "bin").mkdir(parents=True)
    shutil.copy2(BIN / "orch", hub / "bin" / "orch")
    shutil.copytree(BIN.parent / "lib", hub / "lib")
    worker = tmp_path / "fake-claude"
    worker.write_text(FAKE_WORKER.format(python=sys.executable))
    worker.chmod(0o755)

    n = 4
    git_env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.test",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.test"}
    repos = {}
    for i in range(n):
        repo = tmp_path / f"repo{i}"
        repo.mkdir()
        for cmd in (["git", "init", "-q", "-b", "main"], ["git", "commit", "-q", "--allow-empty", "-m", "init"]):
            subprocess.run(cmd, cwd=repo, env=git_env, check=True, capture_output=True)
        repos[f"r{i}"] = {"name": f"repo{i}", "path": str(repo), "default_branch": "main"}
    (hub / "repos.json").write_text(json.dumps({"repos": repos}))
    (hub / "state").mkdir()
    (hub / "state" / "ledger.json").write_text(json.dumps({"tasks": {}}))

    env = {**git_env, "ORCH_CLAUDE_BIN": str(worker),
           "ORCH_CONFIG_DIR": str(hub), "ORCH_STATE_DIR": str(hub / "state")}
    env.pop("TMUX", None)
    start = time.monotonic()
    procs = [
        subprocess.Popen(
            [sys.executable, str(hub / "bin" / "orch"), "spawn", f"r{i}", "s", "--brief", "go"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        for i in range(n)
    ]
    outs = [p.communicate(timeout=20)[0] for p in procs]
    assert all(p.returncode == 0 for p in procs), outs
    assert time.monotonic() - start < 5

    tasks = json.loads((hub / "state" / "ledger.json").read_text())["tasks"]
    assert sorted(tasks) == [f"r{i}-s" for i in range(n)]
    for rec in tasks.values():
        assert rec["status"] == "in_review", rec
        assert rec["session_id"] == "sid-fake"
        assert rec["last_context_tokens"] == 3000
        assert len(rec["claim_id"]) == 32


def test_late_worker_writes_nothing_to_a_respawned_task(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a", claim_id="old", created_at="t0")}})
    respawned = _task(env.tmp, "a", claim_id="new", created_at="t1", status="running", turns=1)

    def during(task_id, on_live):
        orch.mutate_ledger(lambda ledger: ledger["tasks"].__setitem__(task_id, dict(respawned)))
        on_live({"last_context_tokens": 900, "last_context_pct": 0.45})

    _install_worker(monkeypatch, during)
    orch.cmd_resume(_resume_args("a"))
    assert env.read()["tasks"]["a"] == respawned


def test_late_cleanup_and_merge_leave_a_respawned_task_alone(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a", claim_id="old", created_at="t0")}})
    respawned = _task(env.tmp, "a", claim_id="new", created_at="t0", status="running")

    def hook(cmd):
        if cmd[:3] in (["git", "branch", "-D"], ["gh", "pr", "create"]):
            orch.mutate_ledger(lambda ledger: ledger["tasks"].__setitem__("a", dict(respawned)))

    fake_run, _ = _fake_run_factory(hook)
    monkeypatch.setattr(orch, "run", fake_run)
    orch.cmd_cleanup(argparse.Namespace(task_id="a"))
    assert env.read()["tasks"]["a"] == respawned

    env.write({"tasks": {"a": _task(env.tmp, "a", claim_id="old", created_at="t0")}})
    orch.cmd_merge(argparse.Namespace(task_id="a", open=False, title=None, body=None))
    assert env.read()["tasks"]["a"] == respawned


def test_same_second_rollback_leaves_the_newer_claim_alone(env, monkeypatch):
    env.write({"tasks": {}})
    monkeypatch.setattr(orch, "now_iso", lambda: "2026-12-22T10:00:00+00:00")
    newer: dict = {}

    def hook(cmd):
        if cmd[:3] == ["git", "worktree", "add"]:
            # The claim was cleaned and respawned within the same second.
            def _swap(ledger):
                newer.update(ledger["tasks"]["demo-s1"], claim_id="newer")
                ledger["tasks"]["demo-s1"] = dict(newer)

            orch.mutate_ledger(_swap)

    fake_run, _ = _fake_run_factory(hook, fail_on=["git", "worktree", "add"])
    monkeypatch.setattr(orch, "run", fake_run)
    with pytest.raises(SystemExit):
        orch.cmd_spawn(_spawn_args())
    assert env.read()["tasks"]["demo-s1"] == newer


@pytest.mark.parametrize("exc", [KeyboardInterrupt, OSError])
def test_spawn_rolls_back_claim_interrupted_right_after_save(env, monkeypatch, exc):
    old = _task(env.tmp, "demo-s1", status="merged")
    env.write({"tasks": {"demo-s1": old, "b": _task(env.tmp, "b")}})
    real_save = orch.save_ledger
    calls = []

    def save_then_raise(ledger):
        real_save(ledger)
        calls.append(1)
        if len(calls) == 1:
            raise exc("interrupted after the ledger was replaced")

    monkeypatch.setattr(orch, "save_ledger", save_then_raise)
    fake_run, _ = _fake_run_factory()
    monkeypatch.setattr(orch, "run", fake_run)
    with pytest.raises(exc):
        orch.cmd_spawn(_spawn_args())
    assert env.read()["tasks"]["demo-s1"] == old


@pytest.mark.parametrize("prior", [None, "cleaned"])
@pytest.mark.parametrize("exc", [KeyboardInterrupt, OSError])
def test_spawn_rollback_is_safe_when_the_claim_never_landed(env, monkeypatch, exc, prior):
    ledger = {"tasks": {"b": _task(env.tmp, "b")}}
    if prior:
        ledger["tasks"]["demo-s1"] = _task(env.tmp, "demo-s1", status=prior)
    env.write(ledger)
    calls = []
    real_save = orch.save_ledger

    def raise_first(data):
        calls.append(1)
        if len(calls) == 1:
            raise exc("interrupted before the save")
        real_save(data)

    monkeypatch.setattr(orch, "save_ledger", raise_first)
    fake_run, _ = _fake_run_factory()
    monkeypatch.setattr(orch, "run", fake_run)
    with pytest.raises(exc):
        orch.cmd_spawn(_spawn_args())
    assert env.read() == ledger
    assert len(calls) == 1  # rollback found nothing to undo and wrote nothing


def _ctx_guard_worker(monkeypatch, during):
    calls = []

    def fake_worker(**kw):
        calls.append(kw["turn"])
        kw["on_live_update"]({"last_context_tokens": 500, "last_context_pct": 0.25})
        if len(calls) == 1:
            during(kw["task_id"])
        p = _payload(kw["task_id"], kw["turn"])
        p["_stopped_by_ctx_guard"] = True
        return p

    monkeypatch.setattr(orch, "run_claude_worker", fake_worker)
    fake_run, _ = _fake_run_factory()
    monkeypatch.setattr(orch, "run", fake_run)


def _relay_resume_args(task_id):
    args = _resume_args(task_id)
    args.max_relays = 1
    return args


def test_relay_and_pause_writes_keep_concurrent_changes(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a"), "b": _task(env.tmp, "b")}})

    def during(task_id):
        orch.update_task_fields(task_id, {"review_count": 5, "pr_url": "https://example.test/pr/2"})
        orch.update_task_fields("b", {"turns": 8})

    _ctx_guard_worker(monkeypatch, during)
    orch.cmd_resume(_relay_resume_args("a"))

    tasks = env.read()["tasks"]
    assert tasks["b"]["turns"] == 8
    rec = tasks["a"]
    assert (rec["review_count"], rec["pr_url"]) == (5, "https://example.test/pr/2")
    assert (rec["status"], rec["relays"], rec["turns"], rec["needs_reset"]) == ("paused_ctx", 1, 3, True)


@pytest.mark.parametrize("terminal", ["cleaned", "merged"])
def test_relay_and_pause_writes_keep_terminal_status(env, monkeypatch, capsys, terminal):
    env.write({"tasks": {"a": _task(env.tmp, "a")}})

    def during(task_id):
        orch.update_task_fields(task_id, {"status": terminal})

    _ctx_guard_worker(monkeypatch, during)
    orch.cmd_resume(_relay_resume_args("a"))

    rec = env.read()["tasks"]["a"]
    assert rec["status"] == terminal
    assert rec["relays"] == 1
    assert f"Status: {terminal}" in capsys.readouterr().out


def test_reinserted_record_stays_terminal_after_a_blocked_write(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a")}})

    def during(task_id, on_live):
        orch.update_task_fields(task_id, {"status": "cleaned"})
        on_live({"last_context_tokens": 600, "last_context_pct": 0.3})  # blocked: task_rec turns cleaned
        orch.mutate_ledger(lambda ledger: ledger["tasks"].pop(task_id))  # old code erases it
        on_live({"last_context_tokens": 700, "last_context_pct": 0.35})
        assert env.read()["tasks"][task_id]["status"] == "cleaned"

    _install_worker(monkeypatch, during)
    orch.cmd_resume(_resume_args("a"))
    rec = env.read()["tasks"]["a"]
    assert rec["status"] == "cleaned"
    assert rec["turns"] == 2


def test_finish_write_restores_turns(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a")}})

    def during(task_id, on_live):
        orch.update_task_fields(task_id, {"turns": 1})  # an old-code snapshot sets turns back

    _install_worker(monkeypatch, during)
    orch.cmd_resume(_resume_args("a"))
    assert env.read()["tasks"]["a"]["turns"] == 2


def test_merge_open_does_not_demote_a_merged_task(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a", status="merged")}})
    fake_run, _ = _fake_run_factory()
    monkeypatch.setattr(orch, "run", fake_run)
    orch.cmd_merge(argparse.Namespace(task_id="a", open=True, title=None, body=None))
    rec = env.read()["tasks"]["a"]
    assert rec["status"] == "merged"
    assert rec["pr_url"] == "https://example.test/pr/7"


def test_resume_exits_if_task_became_terminal_after_load(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a")}})
    real_read = orch.read_text_or_file

    def read_and_clean(val):
        orch.update_task_fields("a", {"status": "cleaned"})  # cleaned between load and start
        return real_read(val)

    monkeypatch.setattr(orch, "read_text_or_file", read_and_clean)
    started = []
    monkeypatch.setattr(orch, "run_claude_worker", lambda **kw: started.append(kw))
    with pytest.raises(SystemExit) as exc:
        orch.cmd_resume(_resume_args("a"))
    assert "became cleaned" in str(exc.value)
    assert not started
    assert env.read()["tasks"]["a"]["status"] == "cleaned"


def test_resume_of_a_task_loaded_as_cleaned_may_restart(env, monkeypatch):
    env.write({"tasks": {"a": _task(env.tmp, "a", status="cleaned")}})
    _install_worker(monkeypatch, lambda task_id, on_live: None)
    orch.cmd_resume(_resume_args("a"))
    assert env.read()["tasks"]["a"]["status"] == "in_review"


def test_spawn_of_active_slug_exits_before_any_git_call(env, monkeypatch):
    env.write({"tasks": {"demo-s1": _task(env.tmp, "demo-s1", status="running")}})
    fake_run, calls = _fake_run_factory()
    monkeypatch.setattr(orch, "run", fake_run)
    with pytest.raises(SystemExit) as exc:
        orch.cmd_spawn(_spawn_args())
    assert "Active task 'demo-s1' already exists" in str(exc.value)
    assert calls == []


def test_unchanged_mutation_does_not_rewrite_the_file(env):
    env.write({"tasks": {"a": _task(env.tmp, "a", claim_id="new")}})
    ino = env.file.stat().st_ino
    stale = _task(env.tmp, "a", claim_id="old")
    assert orch.write_own_fields(stale, {"turns": 9}) is False
    assert orch.update_task_fields("a", {"turns": 1}) is True  # same value as stored
    assert env.file.stat().st_ino == ino


@pytest.mark.parametrize("command", ["cleanup", "merge", "merge --open"])
def test_finished_merge_and_cleanup_are_reported_when_the_ledger_vanished(env, monkeypatch, capsys, command):
    env.write({"tasks": {"a": _task(env.tmp, "a", claim_id="c", created_at="t0")}})

    def hook(cmd):
        if cmd[:3] in (["git", "branch", "-D"], ["gh", "pr", "create"]):
            orch.LEDGER_FILE.unlink(missing_ok=True)

    fake_run, _ = _fake_run_factory(hook)
    monkeypatch.setattr(orch, "run", fake_run)
    if command == "cleanup":
        orch.cmd_cleanup(argparse.Namespace(task_id="a"))
    else:
        orch.cmd_merge(argparse.Namespace(task_id="a", open="--open" in command, title=None, body=None))
    out = capsys.readouterr()
    assert out.out.strip() and "not recorded" in out.err
    assert not orch.LEDGER_FILE.exists()
