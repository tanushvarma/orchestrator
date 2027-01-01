import argparse
import importlib.util
import os
import shlex
import shutil
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
BIN = Path(__file__).resolve().parent.parent / "bin"


def _load(name, fname):
    loader = SourceFileLoader(name, str(BIN / fname))
    spec = importlib.util.spec_from_file_location(name, str(BIN / fname), loader=loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


orch = _load("orch_brief_mod", "orch")

REQUIRED_RULES = (
    "Never push or merge to the default branch; work lands through a PR after approval.",
    "Run heavy local jobs (training, big test suites, process pools) via "
    f"`{shlex.quote(str(ROOT / 'bin' / 'heavy-slot'))} -- <cmd>`.",
    "Never send secrets, credentials, private or proprietary data (including competition/client data and personal details) to external agents.",
)


def _assert_ends_with_rules(text: str) -> None:
    tail = text.rstrip("\n").splitlines()[-len(REQUIRED_RULES):]
    assert tail == [f"- {rule}" for rule in REQUIRED_RULES]


def test_worker_brief_ends_with_always_on_rules():
    prompt = orch.build_worker_prompt("orch/x", "main", "Do the thing.", "pytest -q")
    assert "Task Brief:\nDo the thing.\n" in prompt
    assert "Test command: `pytest -q`" in prompt
    _assert_ends_with_rules(prompt)


def test_heavy_job_rule_names_a_command_that_works_from_a_path_with_spaces(tmp_path):
    hub = tmp_path / "my hub"
    for name in ("bin", "lib"):
        shutil.copytree(ROOT / name, hub / name, ignore=shutil.ignore_patterns("__pycache__"))
    copy = _load("orch_brief_spaces_mod", hub / "bin" / "orch")
    rule = next(r for r in copy.WORKER_ALWAYS_ON_RULES if "heavy" in r)
    command = shlex.split(rule.split("`")[1].removesuffix(" -- <cmd>"))
    assert command == [str(hub / "bin" / "heavy-slot")]
    assert os.access(command[0], os.X_OK)


def test_worker_brief_without_test_cmd_still_ends_with_rules():
    prompt = orch.build_worker_prompt("orch/x", "main", "Brief")
    assert "Test command" not in prompt
    _assert_ends_with_rules(prompt)


def test_relay_handoff_ends_with_always_on_rules(tmp_path, monkeypatch):
    monkeypatch.setattr(orch, "HANDOFFS_DIR", tmp_path / "handoffs")
    monkeypatch.setattr(orch, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(orch, "run", lambda *a, **k: SimpleNamespace(stdout="", stderr="", returncode=0))
    path = orch.write_relay_handoff(
        task_id="t1",
        repo="r",
        branch="orch/x",
        base_branch="main",
        worktree=tmp_path,
        relay_index=1,
        tokens=100,
        ctx_window=1000,
        context_budget_tokens=500,
        brief="Brief",
    )
    _assert_ends_with_rules(path.read_text(encoding="utf-8"))


def _run_resume(
    tmp_path, monkeypatch, task_extra: dict, force_fresh: bool = False, cfg: dict | None = None, model: str | None = None
) -> dict:
    worktree = tmp_path / "wt"
    worktree.mkdir()
    task = {
        "task_id": "t1",
        "repo": "r",
        "worktree": str(worktree),
        "branch": "orch/x",
        "base_branch": "main",
        "turns": 1,
        "status": "in_review",
        **task_extra,
    }
    ledger = {"tasks": {"t1": task}}
    captured: dict = {}

    def fake_guard(**kwargs):
        captured.update(kwargs)
        kwargs["task_rec"]["last_log"] = str(tmp_path / "log.json")
        return {"result": "done"}, 0

    monkeypatch.setattr(orch, "load_config", lambda: cfg or {})
    monkeypatch.setattr(orch, "load_ledger", lambda: ledger)
    monkeypatch.setattr(orch, "run", lambda *a, **k: SimpleNamespace(stdout="", stderr="", returncode=0))
    monkeypatch.setattr(orch, "run_worker_with_context_guard", fake_guard)
    args = argparse.Namespace(
        task_id="t1",
        feedback="Fix the bug.",
        force_fresh=force_fresh,
        max_relays=None,
        agent=None,
        model=model,
        allowed_tools=None,
    )
    orch.cmd_resume(args)
    return captured


def test_resume_same_session_prompt_ends_with_always_on_rules(tmp_path, monkeypatch):
    captured = _run_resume(tmp_path, monkeypatch, {"session_id": "sid-old"})
    assert captured["initial_resume_sid"] == "sid-old"
    assert "Fix the bug." in captured["initial_prompt"]
    _assert_ends_with_rules(captured["initial_prompt"])


def test_resume_fresh_reset_prompt_ends_with_rules_and_clears_session(tmp_path, monkeypatch):
    captured = _run_resume(tmp_path, monkeypatch, {"session_id": "sid-old", "needs_reset": True})
    assert captured["initial_resume_sid"] is None
    assert "fresh 0%-context worker" in captured["initial_prompt"]
    assert "Fix the bug." in captured["initial_prompt"]
    _assert_ends_with_rules(captured["initial_prompt"])


@pytest.mark.parametrize(
    ("task_extra", "cli_model", "expected"),
    [
        ({"model": "claude-opus-5-5"}, None, "opus"),
        ({"model": "claude-sonnet-5-5", "requested_model": "sonnet"}, None, "sonnet"),
        ({"model": "claude-sonnet-5-5", "requested_model": "sonnet"}, "haiku", "haiku"),
    ],
)
def test_resume_model_is_never_the_resolved_version(tmp_path, monkeypatch, task_extra, cli_model, expected):
    captured = _run_resume(tmp_path, monkeypatch, task_extra, cfg={"default_worker_model": "opus"}, model=cli_model)
    assert captured["model"] == expected
