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


orch = _load("orch_review_agy_mod", "orch")

TASK_ID = "demo-task"
AGY_TEXT = "AGY-FINDING-SENTINEL bin/x.py:12 off-by-one"
CODEX_TEXT = "APPROVE codex says fine"


class Env:
    """Wires cmd_review to fakes: ledger in memory, git via run(), ext-agent and codex recorded."""

    def __init__(self, tmp_path, monkeypatch, diff="diff --git a/x b/x\n+1\n"):
        self.tmp = tmp_path
        self.calls: list[str] = []
        self.codex_prompts: list[str] = []
        self.agy_cmds: list[list[str]] = []
        self.agy_prompts: list[str] = []
        self.saves = 0
        self.agy_mode = "ok"
        wt = tmp_path / "wt"
        wt.mkdir()
        self.ledger = {
            "tasks": {
                TASK_ID: {
                    "worktree": str(wt),
                    "base_branch": "main",
                    "repo": "demo",
                    "branch": f"orch/{TASK_ID}",
                    "brief": "do the thing",
                    "review_count": 2,
                }
            }
        }
        self.logs = tmp_path / "logs"
        ext = tmp_path / "ext-agent"
        ext.write_text("#!/bin/sh\n")
        ext.chmod(0o755)
        self.ext = ext

        monkeypatch.setattr(orch, "LOGS_DIR", self.logs)
        monkeypatch.setattr(orch, "EXT_AGENT_BIN", ext)
        monkeypatch.setattr(orch, "load_ledger", lambda: self.ledger)
        monkeypatch.setattr(orch, "save_ledger", self._save)
        monkeypatch.setattr(orch.shutil, "which", lambda name: f"/usr/bin/{name}")
        monkeypatch.setattr(orch, "_find_cursor_agent", lambda: "/usr/bin/cursor-agent")
        monkeypatch.setattr(orch, "_load_shared_review_rubric", lambda: "RUBRIC-SENTINEL")

        def fake_git(cmd, cwd=None, check=True, capture=True):
            out = ""
            if cmd[:2] == ["git", "diff"]:
                out = diff
            elif cmd[:2] == ["git", "log"]:
                out = "abc123 commit one"
            return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

        monkeypatch.setattr(orch, "run", fake_git)
        monkeypatch.setattr(orch.subprocess, "run", self._fake_agy)

        def fake_codex(codex_bin, wt, prompt, log, env, model=None):
            self.calls.append("codex")
            self.codex_prompts.append(prompt)
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(CODEX_TEXT + "\n")
            return CODEX_TEXT, log

        def fake_cursor(cursor_bin, wt, prompt, log, env, model=None):
            self.calls.append("cursor")
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("cursor ok\n")
            return "cursor ok", log

        monkeypatch.setattr(orch, "_run_codex_review", fake_codex)
        monkeypatch.setattr(orch, "_run_cursor_review", fake_cursor)

    def _save(self, ledger):
        self.saves += 1

    def _fake_agy(self, cmd, **kw):
        self.calls.append("agy")
        self.agy_cmds.append(cmd)
        self.agy_prompts.append(Path(cmd[cmd.index("-f") + 1]).read_text())
        mode = self.agy_mode
        if mode == "timeout":
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        if mode == "missing":
            raise FileNotFoundError(cmd[0])
        if mode == "quota":
            return subprocess.CompletedProcess(cmd, 3, stdout="", stderr="quota exhausted\n")
        answer = self.tmp / "agy-answer.md"
        answer.write_text("" if mode == "empty" else AGY_TEXT + "\n")
        return subprocess.CompletedProcess(cmd, 0, stdout=f"status: running\nanswer: {answer}\n", stderr="")

    @property
    def task(self):
        return self.ledger["tasks"][TASK_ID]


def _args(reviewer="codex"):
    return argparse.Namespace(task_id=TASK_ID, reviewer=reviewer, model=None, extra=None)


def test_agy_runs_before_codex_and_is_printed_first(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    orch.cmd_review(_args())
    assert env.calls == ["agy", "codex"]
    out = capsys.readouterr().out
    assert out.index("=== AGY FIRST-CHECK ===") < out.index(AGY_TEXT) < out.index(CODEX_TEXT)
    agy_log = env.logs / f"{TASK_ID}-review-agy-3.md"
    assert f"[review saved: {agy_log}]" in out


def test_agy_command_shape(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    orch.cmd_review(_args())
    cmd = env.agy_cmds[0]
    assert cmd[:2] == [str(env.ext), "agy"]
    assert cmd[cmd.index("-j") + 1] == "review"
    assert cmd[cmd.index("-n") + 1] == f"{TASK_ID}-review-3"
    assert cmd[cmd.index("-d") + 1] == env.task["worktree"]
    assert cmd[cmd.index("-b") + 1] == "main"
    assert cmd[cmd.index("-t") + 1] == str(orch.AGY_FIRST_CHECK_TIMEOUT_S)


def test_agy_prompt_inlines_rubric_and_has_no_git_instructions(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    orch.cmd_review(_args())
    prompt = env.agy_prompts[0]
    assert "RUBRIC-SENTINEL" in prompt
    assert "do the thing" in prompt and "abc123 commit one" in prompt
    assert "git diff" not in prompt
    assert "~/.codex/AGENTS.md" not in prompt
    assert "path:line" in prompt


def test_codex_prompt_has_no_agy_text_and_is_unchanged(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    orch.cmd_review(_args())
    prompt = env.codex_prompts[0]
    assert AGY_TEXT not in prompt
    assert "AGY" not in prompt and "agy" not in prompt
    assert prompt.startswith(
        "Review the changes on this branch strictly in read-only mode using the rubric and output format in ~/.codex/AGENTS.md.\n"
    )
    assert "Inspect `git diff main...HEAD`" in prompt


def test_agy_log_stored_separately_and_review_count_unaffected(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    orch.cmd_review(_args())
    agy_log = env.logs / f"{TASK_ID}-review-agy-3.md"
    codex_log = env.logs / f"{TASK_ID}-review-codex-3.md"
    assert agy_log.read_text().strip() == AGY_TEXT
    assert env.task["last_agy_review_log"] == str(agy_log)
    assert env.task["review_count"] == 3
    assert env.task["last_review_logs"] == {"codex": str(codex_log)}
    assert env.task["last_review_log"] == str(codex_log)


@pytest.mark.parametrize(
    "mode, reason_part",
    [
        ("quota", "exit 3"),
        ("timeout", "timed out"),
        ("missing", "could not start"),
        ("empty", "empty answer"),
    ],
)
def test_agy_failure_does_not_block_codex(tmp_path, monkeypatch, capsys, mode, reason_part):
    env = Env(tmp_path, monkeypatch)
    env.agy_mode = mode
    orch.cmd_review(_args())
    assert env.calls == ["agy", "codex"]
    cap = capsys.readouterr()
    warn = [l for l in cap.err.splitlines() if l.startswith("WARN agy first-check skipped:")]
    assert len(warn) == 1 and reason_part in warn[0]
    assert "AGY FIRST-CHECK" not in cap.out
    assert CODEX_TEXT in cap.out
    assert "last_agy_review_log" not in env.task
    assert env.task["review_count"] == 3
    assert not (env.logs / f"{TASK_ID}-review-agy-3.md").exists()


def test_missing_ext_agent_binary_skips_without_calling(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    monkeypatch.setattr(orch, "EXT_AGENT_BIN", tmp_path / "nope")
    orch.cmd_review(_args())
    assert env.calls == ["codex"]
    assert "WARN agy first-check skipped: ext-agent not found" in capsys.readouterr().err


def test_codex_failure_exit_semantics_unchanged_after_agy_failure(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    env.agy_mode = "quota"

    def failing_codex(*a, **k):
        raise RuntimeError("codex review failed (exit 1):\nboom")

    monkeypatch.setattr(orch, "_run_codex_review", failing_codex)
    with pytest.raises(SystemExit) as exc:
        orch.cmd_review(_args())
    assert str(exc.value.code) == "codex review failed (exit 1):\nboom"


def test_agy_skipped_on_empty_diff(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch, diff="")
    with pytest.raises(SystemExit) as exc:
        orch.cmd_review(_args())
    assert "Empty diff" in str(exc.value.code)
    assert env.calls == []


def test_cursor_alone_runs_no_agy(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    orch.cmd_review(_args("cursor"))
    assert env.calls == ["cursor"]
    assert "last_agy_review_log" not in env.task


def test_both_runs_agy_once_before_reviewers(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    orch.cmd_review(_args("both"))
    assert env.calls[0] == "agy"
    assert sorted(env.calls[1:]) == ["codex", "cursor"]
    assert env.task["review_count"] == 3
    assert set(env.task["last_review_logs"]) == {"codex", "cursor"}
