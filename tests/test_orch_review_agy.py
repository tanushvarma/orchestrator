import argparse
import importlib.util
import json
import threading
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
REAL_RUN = subprocess.run


def _load(name, fname):
    loader = SourceFileLoader(name, str(BIN / fname))
    spec = importlib.util.spec_from_file_location(name, str(BIN / fname), loader=loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


orch = _load("orch_review_agy_mod", "orch")
hud = _load("orch_hud_review_agy_mod", "orch-hud")

TASK_ID = "demo-task"
AGY_TEXT = "AGY-FINDING-SENTINEL bin/x.py:12 off-by-one"
CODEX_TEXT = "APPROVE codex says fine"


class Env:
    """Wires cmd_review to fakes: ledger on disk in tmp, git via run(), ext-agent and codex recorded."""

    def __init__(self, tmp_path, monkeypatch, diff="diff --git a/x b/x\n+1\n"):
        self.tmp = tmp_path
        self.calls: list[str] = []
        self.codex_prompts: list[str] = []
        self.cursor_prompts: list[str] = []
        self.agy_cmds: list[list[str]] = []
        self.agy_prompts: list[str] = []
        self.agy_mode = "ok"
        self.during_agy = None
        self.head = "a" * 40
        wt = tmp_path / "wt"
        wt.mkdir()
        self.common_dir = tmp_path / "repo" / ".git"
        self.common_dir.mkdir(parents=True)
        self.repos_file = tmp_path / "repos.json"
        self.repos_file.write_text(json.dumps({"repos": {"demo": {"path": str(tmp_path / "repo"), "external_agents": True}}}))
        self.hub = tmp_path / "hub"
        self.rubric_file = self.hub / "rules" / "review.md"
        self.rubric_file.parent.mkdir(parents=True)
        self.rubric_file.write_text("RUBRIC-SENTINEL\n")
        ledger = {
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
        self.ledger_file = tmp_path / "state" / "ledger.json"
        self.ledger_file.parent.mkdir()
        self.ledger_file.write_text(json.dumps(ledger))
        self.logs = tmp_path / "logs"
        ext = tmp_path / "ext-agent"
        ext.write_text("#!/bin/sh\n")
        ext.chmod(0o755)
        self.ext = ext

        monkeypatch.setattr(orch, "LOGS_DIR", self.logs)
        monkeypatch.setattr(orch, "EXT_AGENT_BIN", ext)
        monkeypatch.setattr(orch, "LEDGER_FILE", self.ledger_file)
        monkeypatch.setattr(orch, "LEDGER_LOCK_FILE", tmp_path / "state" / "ledger.lock")
        self.ledger_ops: list[str] = []
        for name in ("_ledger_lock", "save_ledger"):
            monkeypatch.setattr(orch, name, self._spy(name, getattr(orch, name)))
        monkeypatch.setattr(orch.shutil, "which", lambda name: f"/usr/bin/{name}")
        monkeypatch.setattr(orch, "_find_cursor_agent", lambda: "/usr/bin/cursor-agent")
        monkeypatch.setattr(orch, "HUB_DIR", self.hub)
        monkeypatch.setattr(orch, "REPOS_FILE", self.repos_file)
        monkeypatch.setenv("ORCH_CONFIG_DIR", str(tmp_path))
        monkeypatch.setattr(orch, "REVIEW_RUBRIC_FILE", self.rubric_file, raising=False)

        def fake_git(cmd, cwd=None, check=True, capture=True):
            out = ""
            if cmd[:2] == ["git", "diff"]:
                out = diff
            elif cmd[:2] == ["git", "log"]:
                out = "abc123 commit one"
            elif cmd[:2] == ["git", "status"]:
                out = "?? private-notes.txt"
            elif cmd == ["git", "rev-parse", "--git-common-dir"]:
                out = f"{self.common_dir}\n"
            elif cmd == ["git", "rev-parse", "--show-toplevel"]:
                out = f"{cwd}\n"
            elif cmd[:3] == ["git", "worktree", "list"]:
                out = f"worktree {self.common_dir.parent}\nbare\n\nworktree {wt}\nHEAD {self.head}\n\n"
            elif cmd[:2] == ["git", "rev-parse"]:
                out = self.head + "\n"
            return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

        monkeypatch.setattr(orch, "run", fake_git)
        monkeypatch.setattr(orch.external_agents, "_git", lambda path, *a: fake_git(["git", *a], path).stdout.rstrip("\n"))
        monkeypatch.setattr(orch, "_run_ext_agent", self._fake_agy)

        def fake_codex(codex_bin, wt, prompt, log, env, model=None):
            self.calls.append("codex")
            self.codex_prompts.append(prompt)
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(CODEX_TEXT + "\n")
            return CODEX_TEXT, log

        def fake_cursor(cursor_bin, wt, prompt, log, env, model=None):
            self.calls.append("cursor")
            self.cursor_prompts.append(prompt)
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("cursor ok\n")
            return "cursor ok", log

        monkeypatch.setattr(orch, "_run_codex_review", fake_codex)
        monkeypatch.setattr(orch, "_run_cursor_review", fake_cursor)

    def _spy(self, name, real):
        def wrapper(*args, **kw):
            self.ledger_ops.append(name)
            return real(*args, **kw)

        return wrapper

    def _fake_agy(self, cmd, cwd, timeout):
        self.calls.append("agy")
        self.agy_cmds.append(cmd)
        self.agy_prompts.append(Path(cmd[cmd.index("-f") + 1]).read_text())
        if self.during_agy:
            self.during_agy()
        mode = self.agy_mode
        if mode == "timeout":
            raise subprocess.TimeoutExpired(cmd, timeout)
        if mode == "missing":
            raise FileNotFoundError(cmd[0])
        if mode == "usage":
            return subprocess.CompletedProcess(cmd, 2, stdout="", stderr="ext-agent: -t must be a number\n")
        if mode == "refused":
            line = orch.external_agents.REFUSAL_PREFIX + "external_agents is false for alias 'demo'.\n"
            return subprocess.CompletedProcess(cmd, 2, stdout="", stderr=line)
        if mode == "quota":
            return subprocess.CompletedProcess(cmd, 3, stdout="", stderr="quota exhausted\n")
        answer = self.tmp / "agy-answer.md"
        answer.write_text("" if mode == "empty" else AGY_TEXT + "\n")
        return subprocess.CompletedProcess(cmd, 0, stdout=f"status: running\nanswer: {answer}\n", stderr="")

    @property
    def ledger(self):
        return json.loads(self.ledger_file.read_text())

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
    assert "do the thing" in prompt
    assert f"Head commit: {env.head}" in prompt
    assert "git diff" not in prompt
    assert "~/.codex/AGENTS.md" not in prompt
    assert "path:line" in prompt
    # ext-agent appends the privacy-filtered log and diff; nothing unfiltered goes in the prompt
    assert "abc123 commit one" not in prompt
    assert "private-notes.txt" not in prompt
    assert "Working Tree Status" not in prompt


def test_codex_prompt_is_exact_and_has_no_agy_text(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    orch.cmd_review(_args())
    expected = (
        "RUBRIC-SENTINEL\n\n"
        "---\n\n"
        "Review the changes on this branch strictly in read-only mode using the rubric and output format above.\n"
        f"Task ID: {TASK_ID}\n"
        "Repo: demo\n"
        f"Branch: orch/{TASK_ID} (base: main)\n"
        "\n"
        "Task Brief:\ndo the thing\n\n"
        "Commits (main..HEAD):\nabc123 commit one\n"
        "\n"
        "Inspect `git diff main...HEAD` and any relevant files in this worktree to verify spec compliance, "
        "correctness, edge cases, architecture, and attribution hygiene. Do not attempt any edits or mutating commands.\n"
    )
    assert env.codex_prompts == [expected]
    assert AGY_TEXT not in env.codex_prompts[0]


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


def test_agy_ledger_write_failure_still_prints_saved_review(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    real_mutate = orch.mutate_task

    def failing_mutate(task_id, mutate):
        if getattr(mutate, "__name__", "") == "_record_agy":
            raise OSError("disk\nfull")
        return real_mutate(task_id, mutate)

    monkeypatch.setattr(orch, "mutate_task", failing_mutate)
    orch.cmd_review(_args())
    assert env.calls == ["agy", "codex"]
    cap = capsys.readouterr()
    agy_log = env.logs / f"{TASK_ID}-review-agy-3.md"
    assert cap.err.splitlines() == ["WARN agy first-check ledger update failed: OSError: disk full"]
    assert "=== AGY FIRST-CHECK ===" in cap.out and AGY_TEXT in cap.out
    assert f"[review saved: {agy_log}]" in cap.out
    assert agy_log.read_text().strip() == AGY_TEXT
    assert CODEX_TEXT in cap.out
    assert "last_agy_review_log" not in env.task
    assert env.task["review_count"] == 3


def test_agy_stdout_failure_warns_and_codex_runs(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    real_stdout = sys.stdout

    class FailingOnAgy:
        def write(self, text):
            if "AGY FIRST-CHECK" in text:
                raise OSError("broken\npipe")
            return real_stdout.write(text)

        def flush(self):
            real_stdout.flush()

    monkeypatch.setattr(sys, "stdout", FailingOnAgy())
    orch.cmd_review(_args())
    assert env.calls == ["agy", "codex"]
    cap = capsys.readouterr()
    assert cap.err.splitlines() == ["WARN agy first-check skipped: OSError: broken pipe"]
    assert CODEX_TEXT in cap.out

def test_concurrent_ledger_change_to_other_task_survives(tmp_path, monkeypatch):
    """A competing writer that starts between the review's ledger load and save must not be lost."""
    env = Env(tmp_path, monkeypatch)
    ledger = env.ledger
    ledger["tasks"]["other-task"] = {"status": "running"}
    env.ledger_file.write_text(json.dumps(ledger))

    real_load = orch.load_ledger
    competitor_started = threading.Event()
    competitor_done = threading.Event()
    state = {"armed": False, "thread": None}

    def competitor():
        competitor_started.set()
        orch.update_task_fields("other-task", {"status": "done"})
        competitor_done.set()

    def racing_load():
        data = real_load()
        if state["armed"]:
            # The review now holds its snapshot: let a competitor write. With the lock it
            # blocks until our save; without it, it would finish here and be overwritten.
            state["armed"] = False
            t = threading.Thread(target=competitor)
            state["thread"] = t
            t.start()
            competitor_started.wait(2)
            competitor_done.wait(0.5)
        return data

    monkeypatch.setattr(orch, "load_ledger", racing_load)

    def arm(task):
        state["armed"] = True

    env.during_agy = lambda: arm(None)
    orch.cmd_review(_args())
    state["thread"].join(5)
    assert competitor_done.is_set()
    tasks = env.ledger["tasks"]
    assert tasks["other-task"] == {"status": "done"}
    assert tasks[TASK_ID]["last_agy_review_log"].endswith(f"{TASK_ID}-review-agy-3.md")
    assert tasks[TASK_ID]["review_count"] == 3

def test_update_task_fields_skips_missing_task(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    before = env.ledger_file.read_text()
    assert orch.update_task_fields("ghost-task", {"x": 1}) is False
    assert env.ledger_file.read_text() == before


def test_concurrent_reviews_of_one_task_get_distinct_numbers(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    nested = {"done": False}

    def second_review():
        if not nested["done"]:
            nested["done"] = True
            orch.cmd_review(_args())  # starts while the first review is still in its agy step

    env.during_agy = second_review
    orch.cmd_review(_args())
    for n in (3, 4):
        assert (env.logs / f"{TASK_ID}-review-agy-{n}.md").exists()
        assert (env.logs / f"{TASK_ID}-review-codex-{n}.md").exists()
    task = env.task
    assert task["review_count"] == 4  # the later-finishing #3 does not roll it back
    assert task["review_reserved"] == 4
    assert task["last_agy_review_log"].endswith(f"{TASK_ID}-review-agy-4.md")
    assert task["last_review_log"].endswith(f"{TASK_ID}-review-codex-4.md")
    # next review continues after the highest number
    env.during_agy = None
    orch.cmd_review(_args())
    assert env.task["review_count"] == 5


def test_head_moved_during_agy_discards_result(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)

    def move_head():
        env.head = "b" * 40

    env.during_agy = move_head
    orch.cmd_review(_args())
    assert env.calls == ["agy", "codex"]
    cap = capsys.readouterr()
    warn = [l for l in cap.err.splitlines() if l.startswith("WARN agy first-check skipped:")]
    assert len(warn) == 1 and "HEAD moved" in warn[0]
    assert "AGY FIRST-CHECK" not in cap.out and AGY_TEXT not in cap.out
    assert CODEX_TEXT in cap.out
    assert not (env.logs / f"{TASK_ID}-review-agy-3.md").exists()
    assert "last_agy_review_log" not in env.task


@pytest.mark.parametrize(
    "first_line, verdict, status",
    [
        ("**Verdict: APPROVE**", "APPROVE", "approve"),
        ("Verdict: CHANGES_REQUESTED", "CHANGES_REQUESTED", "changes_requested"),
        ("__BLOCKED__", "BLOCKED", "blocked"),
    ],
)
def test_hud_discovers_numbered_agy_review_log(tmp_path, monkeypatch, first_line, verdict, status):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / f"{TASK_ID}-review-agy-2.md").write_text(f"{first_line}\nfindings\n")
    monkeypatch.setattr(hud, "LOGS_DIR", logs)
    monkeypatch.setattr(hud, "LEDGER_FILE", tmp_path / "missing.json")
    entries = hud.discover_reviewers()
    assert len(entries) == 1
    e = entries[0]
    assert e.extra["task_id"] == TASK_ID
    assert e.extra["reviewer"] == "agy"
    assert e.extra["review_num"] == "2"
    assert e.extra["verdict"] == verdict
    assert e.status == status
    assert hud._agent_card_type(e) == "agy"
