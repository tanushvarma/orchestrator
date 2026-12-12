import argparse
import importlib.util
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"


def _load(name, fname):
    loader = SourceFileLoader(name, str(BIN / fname))
    spec = importlib.util.spec_from_file_location(name, str(BIN / fname), loader=loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


orch = _load("orch_mod", "orch")


def test_sanitize_title_strips_quotes_punctuation_and_whitespace():
    assert orch.sanitize_title('  "Fix   flaky login test."  \n') == "Fix flaky login test"
    assert orch.sanitize_title("'Refactor auth module'!") == "Refactor auth module"
    assert orch.sanitize_title("\n\nFirst line\nsecond line") == "First line"
    assert orch.sanitize_title("") == ""
    assert orch.sanitize_title("   \n  ") == ""


def test_sanitize_title_caps_length_on_word_boundary():
    title = orch.sanitize_title("word " * 30)
    assert len(title) <= orch.BG_TITLE_MAX_CHARS
    assert title.endswith("word")


def test_fallback_title_takes_first_words():
    assert orch.fallback_title("investigate the flaky login test in CI please now") == "investigate the flaky login test in"
    assert orch.fallback_title("fix bug.") == "fix bug"


def test_session_name_uses_middle_dot():
    assert orch.session_name("casmi", "flaky login test") == "casmi · flaky login test"


def test_build_bg_cmd_shape():
    cmd = orch.build_bg_cmd("claude", "casmi · t", "do the thing")
    assert cmd[0] == "claude"
    assert "--bg" in cmd
    assert cmd[cmd.index("--name") + 1] == "casmi · t"
    assert cmd[-2:] == ["--", "do the thing"]


def test_build_bg_cmd_dash_prompt_follows_separator():
    cmd = orch.build_bg_cmd("claude", "n", "-x looks like a flag")
    assert cmd[-2] == "--" and cmd[-1] == "-x looks like a flag"


def test_title_runner_puts_prompt_last_after_separator(monkeypatch):
    seen = {}

    def fake_run(cmd, **k):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout="t\n", stderr="")

    monkeypatch.setattr(orch.subprocess, "run", fake_run)
    orch._run_title_model("claude", "-x looks like a flag")
    cmd = seen["cmd"]
    assert cmd[-2] == "--"
    assert cmd[-1] == orch.BG_TITLE_INSTRUCTION + "-x looks like a flag"
    assert cmd.index("--mcp-config") < cmd.index("--")


def test_generate_title_uses_runner_output():
    assert orch.generate_title("some prompt", runner=lambda p: '"Debug Login Flake."\n') == "Debug Login Flake"


def test_generate_title_falls_back_on_runner_failure():
    def boom(_p):
        raise subprocess.TimeoutExpired(cmd="claude", timeout=30)

    assert orch.generate_title("investigate flaky login test", runner=boom) == "investigate flaky login test"


def test_generate_title_falls_back_on_empty_output():
    assert orch.generate_title("investigate flaky login test", runner=lambda p: "  \n") == "investigate flaky login test"


def test_generate_title_default_runner_never_crashes(monkeypatch):
    def fail(*a, **k):
        raise FileNotFoundError("claude")

    monkeypatch.setattr(orch.subprocess, "run", fail)
    assert orch.generate_title("hello world") == "hello world"


def _bg_args(tmp_path, monkeypatch, **kw):
    monkeypatch.setattr(orch, "load_config", lambda: {"repos": {"demo": {"path": str(tmp_path)}}})
    base = dict(repo="demo", prompt="investigate flaky login test", name=None, dry_run=True)
    base.update(kw)
    return argparse.Namespace(**base)


def test_dry_run_with_name_launches_nothing(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(orch.subprocess, "run", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(orch.subprocess, "Popen", lambda *a, **k: calls.append(a))
    monkeypatch.setenv("ORCH_CLAUDE_BIN", "claude")
    orch.cmd_bg(_bg_args(tmp_path, monkeypatch, name="  flaky login test "))
    out = capsys.readouterr().out
    assert calls == []
    assert "demo · flaky login test" in out
    assert str(tmp_path.resolve()) in out
    assert "--bg" in out


def test_dry_run_without_name_only_runs_title_model(tmp_path, monkeypatch, capsys):
    calls = []

    def fake_run(cmd, **k):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="Login Flake Hunt\n", stderr="")

    monkeypatch.setattr(orch.subprocess, "run", fake_run)
    orch.cmd_bg(_bg_args(tmp_path, monkeypatch))
    out = capsys.readouterr().out
    assert len(calls) == 1 and "--bg" not in calls[0] and "haiku" in calls[0]
    assert "demo · Login Flake Hunt" in out


def test_launch_uses_repo_cwd_and_exit_code(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **k):
        seen["cmd"], seen["cwd"] = cmd, k.get("cwd")
        return subprocess.CompletedProcess(cmd, 3)

    monkeypatch.setattr(orch.subprocess, "run", fake_run)
    with pytest.raises(SystemExit) as exc:
        orch.cmd_bg(_bg_args(tmp_path, monkeypatch, name="t", dry_run=False))
    assert exc.value.code == 3
    assert seen["cwd"] == str(tmp_path.resolve())
    assert seen["cmd"][-2:] == ["--", "investigate flaky login test"] and "--bg" in seen["cmd"]
