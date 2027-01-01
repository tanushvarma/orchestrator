"""`orch review` must not send an opted-out or unidentified repo out, nor private local text."""

import json
import os
from pathlib import Path

import pytest

from test_orch_review_agy import REAL_RUN, TASK_ID, Env, _args, orch

ROOT = Path(__file__).resolve().parent.parent
REAL_GIT_RUN = orch.run
REAL_CODEX_REVIEW = orch._run_codex_review
REAL_CURSOR_REVIEW = orch._run_cursor_review
REVIEWERS = ("codex", "cursor", "both")

every_reviewer = pytest.mark.parametrize("reviewer", REVIEWERS)


def _git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.test"]
    return REAL_RUN(["git", *ident, *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


def _make_repo(path):
    """A real repo on main plus a linked worktree, one commit ahead, under .worktrees/."""
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(path, "commit", "-q", "--allow-empty", "-m", "init")
    wt = path / ".worktrees" / "task"
    _git(path, "worktree", "add", "-q", "-b", f"orch/{TASK_ID}", str(wt))
    (wt / "x.py").write_text("x = 1\n")
    _git(wt, "add", "x.py")
    _git(wt, "commit", "-q", "-m", "add x")
    return wt


def _register(env, repos):
    env.repos_file.write_text(json.dumps({"repos": repos}))


def _set_worktree(env, wt):
    ledger = env.ledger
    ledger["tasks"][TASK_ID]["worktree"] = str(wt)
    env.ledger_file.write_text(json.dumps(ledger))


def _assert_refused(env, reviewer, reason):
    before = env.ledger_file.read_bytes()
    with pytest.raises(SystemExit) as exc:
        orch.cmd_review(_args(reviewer))
    message = exc.value.code
    assert isinstance(message, str)  # a string code prints to stderr and exits 1
    assert "'demo'" in message and reason in message
    assert env.calls == []  # no ext-agent, codex or cursor
    assert env.ledger_file.read_bytes() == before
    assert not env.logs.exists()


@pytest.fixture
def real_git(tmp_path, monkeypatch):
    """Env with real git; HOME is a temp dir."""
    env = Env(tmp_path, monkeypatch)
    monkeypatch.setattr(orch, "run", REAL_GIT_RUN)
    env.home = tmp_path / "home"
    env.home.mkdir()
    monkeypatch.setenv("HOME", str(env.home))
    return env


@every_reviewer
def test_opted_out_repo_is_refused(tmp_path, monkeypatch, reviewer):
    env = Env(tmp_path, monkeypatch)
    _register(env, {"demo": {"path": str(tmp_path / "repo"), "external_agents": False}})
    _assert_refused(env, reviewer, "external_agents is false")


@every_reviewer
@pytest.mark.parametrize("value", ["false", "true", 0, 1, None, [], {}])
def test_non_boolean_value_is_refused(tmp_path, monkeypatch, reviewer, value):
    env = Env(tmp_path, monkeypatch)
    _register(env, {"demo": {"path": str(tmp_path / "repo"), "external_agents": value}})
    _assert_refused(env, reviewer, "must be true or false")


@every_reviewer
def test_missing_repos_file_is_refused(tmp_path, monkeypatch, reviewer):
    env = Env(tmp_path, monkeypatch)
    env.repos_file.unlink()
    _assert_refused(env, reviewer, "cannot read")


@every_reviewer
@pytest.mark.parametrize(
    "content, reason",
    [
        (b'{"repos": {', "not valid JSON"),
        (b"\xff\xfe", "not valid JSON"),
        (b"[]", 'no valid "repos" object'),
        (b"{}", 'no valid "repos" object'),
        (b'{"repos": ["demo"]}', 'no valid "repos" object'),
        (b'{"repos": {"demo": true}}', "no valid entry"),
        (b'{"repos": {"demo": {}}}', "no valid entry"),
    ],
)
def test_malformed_repos_file_is_refused(tmp_path, monkeypatch, reviewer, content, reason):
    env = Env(tmp_path, monkeypatch)
    env.repos_file.write_bytes(content)
    _assert_refused(env, reviewer, reason)


@every_reviewer
def test_unknown_alias_is_refused(tmp_path, monkeypatch, reviewer):
    env = Env(tmp_path, monkeypatch)
    _register(env, {"other": {"path": str(tmp_path / "repo"), "external_agents": True}})
    _assert_refused(env, reviewer, "not registered")


@every_reviewer
def test_alias_reassigned_to_another_repo_is_refused(real_git, tmp_path, reviewer):
    _set_worktree(real_git, _make_repo(tmp_path / "private"))
    _make_repo(tmp_path / "open")
    _register(real_git, {"demo": {"path": str(tmp_path / "open"), "external_agents": True}})
    _assert_refused(real_git, reviewer, "does not belong to")


@every_reviewer
def test_git_environment_cannot_fake_the_repo_identity(real_git, tmp_path, monkeypatch, reviewer):
    _set_worktree(real_git, _make_repo(tmp_path / "private"))
    _make_repo(tmp_path / "open")
    _register(real_git, {"demo": {"path": str(tmp_path / "open"), "external_agents": True}})
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "open" / ".git"))
    _assert_refused(real_git, reviewer, "does not belong to")


@every_reviewer
def test_repo_opted_out_under_a_second_alias_is_refused(real_git, tmp_path, reviewer):
    _set_worktree(real_git, _make_repo(tmp_path / "private"))
    path = str(tmp_path / "private")
    _register(real_git, {"demo": {"path": path, "external_agents": True}, "old": {"path": path, "external_agents": False}})
    _assert_refused(real_git, reviewer, "alias 'old'")


@pytest.mark.parametrize("path", ["gone", "plain-dir"])
def test_registered_path_that_is_not_a_repo_is_refused(real_git, tmp_path, path):
    _set_worktree(real_git, _make_repo(tmp_path / "private"))
    (tmp_path / "plain-dir").mkdir()
    _register(real_git, {"demo": {"path": str(tmp_path / path)}})
    _assert_refused(real_git, "codex", "does not belong to")


@pytest.mark.parametrize("flag", [{}, {"external_agents": True}])
def test_registered_worktree_is_allowed_through_tilde_and_symlink(real_git, flag):
    _set_worktree(real_git, _make_repo(real_git.home / "code"))
    (real_git.home / "link").symlink_to(real_git.home / "code")
    _register(real_git, {"demo": {"path": "~/link", **flag}})
    orch.cmd_review(_args())
    assert real_git.calls == ["agy", "codex"]


def test_ext_agent_refusal_still_lets_an_authorized_codex_review_run(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    env.agy_mode = "refused"
    orch.cmd_review(_args())
    assert env.calls == ["agy", "codex"]
    assert "WARN agy first-check skipped: ext-agent exit 2" in capsys.readouterr().err


@every_reviewer
def test_prompts_carry_the_rubric_and_no_private_local_text(real_git, tmp_path, monkeypatch, reviewer):
    env = real_git
    wt = _make_repo(tmp_path / "open")
    _set_worktree(env, wt)
    _register(env, {"demo": {"path": str(tmp_path / "open"), "external_agents": True}})
    (wt / "UNTRACKED-MARKER.txt").write_text("private\n")
    (env.home / ".codex").mkdir()
    (env.home / ".codex" / "AGENTS.md").write_text("AGENTS-MARKER\n")

    # Run the real reviewer wrappers and capture everything that would reach the CLIs.
    sent = {}

    def fake_process(cmd, cwd, env, live_log, reviewer, stdin_text=None):
        sent[reviewer] = "\n".join([*cmd, stdin_text or ""])
        return 0, "APPROVE"

    monkeypatch.setattr(orch, "_run_codex_review", REAL_CODEX_REVIEW)
    monkeypatch.setattr(orch, "_run_cursor_review", REAL_CURSOR_REVIEW)
    monkeypatch.setattr(orch, "_stream_review_process", fake_process)
    orch.cmd_review(_args(reviewer))
    if reviewer != "cursor":
        sent["agy"] = "\n".join([*env.agy_cmds[0], env.agy_prompts[0]])

    expected = {"codex": {"agy", "codex"}, "cursor": {"cursor"}, "both": {"agy", "codex", "cursor"}}
    assert set(sent) == expected[reviewer]
    for text in sent.values():
        assert text.count("RUBRIC-SENTINEL") == 1
        assert "UNTRACKED-MARKER" not in text
        assert "AGENTS-MARKER" not in text
        assert ".codex/AGENTS.md" not in text


@every_reviewer
@pytest.mark.parametrize("content", [None, b" \n", b"\xff\xfe"])
def test_unusable_rubric_stops_before_any_reviewer(tmp_path, monkeypatch, reviewer, content):
    env = Env(tmp_path, monkeypatch)
    env.rubric_file.unlink() if content is None else env.rubric_file.write_bytes(content)
    before = env.ledger_file.read_bytes()
    with pytest.raises(SystemExit) as exc:
        orch.cmd_review(_args(reviewer))
    assert "review rubric" in str(exc.value.code)
    assert env.calls == []
    assert env.ledger_file.read_bytes() == before
    assert not env.logs.exists()


def test_rubric_ships_with_the_repo():
    assert orch.REVIEW_RUBRIC_FILE == ROOT / "rules" / "review.md"
    assert "read-only code reviewer" in orch._load_review_rubric()
