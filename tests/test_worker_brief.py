import importlib.util
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import SimpleNamespace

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
    "Run heavy local jobs (training, big test suites, process pools) via `~/.claude/bin/heavy-slot -- <cmd>`.",
    "Never send secrets, credentials, competition/client data or personal details to external agents.",
)


def _assert_ends_with_rules(text: str) -> None:
    tail = text.rstrip("\n").splitlines()[-len(REQUIRED_RULES):]
    assert tail == [f"- {rule}" for rule in REQUIRED_RULES]


def test_worker_brief_ends_with_always_on_rules():
    prompt = orch.build_worker_prompt("orch/x", "main", "Do the thing.", "pytest -q")
    assert "Task Brief:\nDo the thing.\n" in prompt
    assert "Test command: `pytest -q`" in prompt
    _assert_ends_with_rules(prompt)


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
