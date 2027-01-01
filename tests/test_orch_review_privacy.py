"""`orch review` must not send an opted-out or unidentified repo out, nor private local text."""

import json
import os
import shutil
from pathlib import Path

import pytest

from test_orch_review_agy import REAL_RUN, TASK_ID, Env, _args, orch

ROOT = Path(__file__).resolve().parent.parent
REAL_GIT_RUN = orch.run
REAL_CHECK_GIT = orch.external_agents._git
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
    assert env.ledger_ops == []  # no lock taken, nothing saved
    assert not orch.LEDGER_LOCK_FILE.exists()
    assert not env.logs.exists()


@pytest.fixture
def real_git(tmp_path, monkeypatch):
    """Env with real git; HOME is a temp dir."""
    env = Env(tmp_path, monkeypatch)
    monkeypatch.setattr(orch, "run", REAL_GIT_RUN)
    monkeypatch.setattr(orch.external_agents, "_git", REAL_CHECK_GIT)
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
        (b'{"repos": {"demo": {"path": "REPO", "external_agents": false, "external_agents": true}}}', "duplicate key"),
        (b'{"repos": {"demo": {"path": "REPO"}}, "budget": NaN}', "NaN"),
        (b'{"repos": {"demo": {"path": "REPO"}}, "budget": -Infinity}', "-Infinity"),
        (b'{"repos": {"demo": {"path": "REPO"}, "bad": "x"}}', "alias 'bad'"),
        (b'{"repos": {"demo": {"path": "REPO"}, "bad": {"path": ""}}}', "alias 'bad'"),
        (b'{"repos": {"demo": {"path": "REPO"}, "bad": {"path": 3}}}', "alias 'bad'"),
        (b'{"repos": {"demo": {"path": "REPO"}, "bad": {"path": "/x", "external_agents": "no"}}}', "true or false for alias 'bad'"),
    ],
)
def test_malformed_repos_file_is_refused(tmp_path, monkeypatch, reviewer, content, reason):
    env = Env(tmp_path, monkeypatch)
    env.repos_file.write_bytes(content.replace(b"REPO", str(tmp_path / "repo").encode()))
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
    _register(real_git, {"demo": {"path": str(tmp_path / path), "external_agents": True}})
    _assert_refused(real_git, "codex", "not the root of a git repo")


def test_registered_subfolder_of_a_repo_is_refused(real_git, tmp_path):
    _set_worktree(real_git, _make_repo(tmp_path / "private"))
    (tmp_path / "private" / "sub").mkdir()
    _register(real_git, {"demo": {"path": str(tmp_path / "private" / "sub"), "external_agents": True}})
    _assert_refused(real_git, "codex", "not the root of a git repo")


def test_task_worktree_that_is_a_subfolder_is_refused(real_git, tmp_path):
    wt = _make_repo(tmp_path / "open")
    (wt / "sub").mkdir()
    _set_worktree(real_git, wt / "sub")
    _register(real_git, {"demo": {"path": str(tmp_path / "open"), "external_agents": True}})
    _assert_refused(real_git, "codex", "does not belong to")


def test_worktree_git_does_not_list_is_refused(real_git, tmp_path):
    wt = _make_repo(tmp_path / "open")
    shutil.copytree(wt, tmp_path / "copy")  # same .git file, so the same common dir, but never registered
    _set_worktree(real_git, tmp_path / "copy")
    _register(real_git, {"demo": {"path": str(tmp_path / "open"), "external_agents": True}})
    _assert_refused(real_git, "codex", "does not belong to")


@pytest.mark.parametrize("flag_gone", [{}, {"external_agents": False}])
def test_another_alias_with_a_path_not_on_disk_does_not_refuse(real_git, tmp_path, flag_gone):
    _set_worktree(real_git, _make_repo(tmp_path / "open"))
    _register(real_git, {"gone": {"path": str(tmp_path / "gone"), **flag_gone},
                         "demo": {"path": str(tmp_path / "open"), "external_agents": True}})
    orch.cmd_review(_args())
    assert real_git.calls == ["agy", "codex"]


def test_registered_worktree_is_allowed_through_tilde_and_symlink(real_git):
    _set_worktree(real_git, _make_repo(real_git.home / "code"))
    (real_git.home / "link").symlink_to(real_git.home / "code")
    _register(real_git, {"demo": {"path": "~/link", "external_agents": True}})
    orch.cmd_review(_args())
    assert real_git.calls == ["agy", "codex"]


@every_reviewer
def test_a_repo_without_an_answer_is_refused_and_told_what_to_add(tmp_path, monkeypatch, reviewer):
    env = Env(tmp_path, monkeypatch)
    _register(env, {"demo": {"path": str(tmp_path / "repo")}})
    _assert_refused(env, reviewer, f"alias 'demo' has no answer in {env.repos_file}: add \"external_agents\": true")


def test_another_repo_without_an_answer_blocks_nothing(real_git, tmp_path):
    _set_worktree(real_git, _make_repo(tmp_path / "open"))
    _make_repo(tmp_path / "unanswered")
    _register(real_git, {"new": {"path": str(tmp_path / "unanswered")},
                         "demo": {"path": str(tmp_path / "open"), "external_agents": True}})
    orch.cmd_review(_args())
    assert real_git.calls == ["agy", "codex"]


@every_reviewer
def test_no_answer_under_a_second_alias_is_refused(real_git, tmp_path, reviewer):
    _set_worktree(real_git, _make_repo(tmp_path / "private"))
    path = str(tmp_path / "private")
    _register(real_git, {"demo": {"path": path, "external_agents": True}, "old": {"path": path}})
    _assert_refused(real_git, reviewer, "alias 'old' has no answer")


def _revoke(env):
    _register(env, {"demo": {"path": str(env.tmp / "repo"), "external_agents": False}})


@pytest.mark.parametrize("reviewer", ["codex", "both"])
def test_permission_revoked_during_agy_stops_the_other_reviewers(tmp_path, monkeypatch, capsys, reviewer):
    env = Env(tmp_path, monkeypatch)
    env.during_agy = lambda: _revoke(env)
    with pytest.raises(SystemExit) as exc:
        orch.cmd_review(_args(reviewer))
    assert env.calls == ["agy"]
    assert exc.value.code.count("external_agents is false") == 1
    assert "Already run: agy." in exc.value.code
    assert "AGY FIRST-CHECK" in capsys.readouterr().out  # the finished review is not lost


@every_reviewer
def test_permission_revoked_before_the_first_dispatch_sends_nothing(tmp_path, monkeypatch, reviewer):
    env = Env(tmp_path, monkeypatch)
    real_reserve = orch.reserve_review_num

    def reserve_then_revoke(task_id):
        num = real_reserve(task_id)
        _revoke(env)
        return num

    monkeypatch.setattr(orch, "reserve_review_num", reserve_then_revoke)
    with pytest.raises(SystemExit) as exc:
        orch.cmd_review(_args(reviewer))
    assert env.calls == []
    assert exc.value.code.endswith(". Nothing was sent.") and "external_agents is false" in exc.value.code


def test_permission_revoked_between_codex_and_cursor_keeps_the_finished_review(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    real_check = orch.external_agents.task_refusal
    checks = []

    def check(*args):
        checks.append(1)
        if len(checks) == 4:  # start, agy, then whichever of codex and cursor starts first
            _revoke(env)
        return real_check(*args)

    monkeypatch.setattr(orch.external_agents, "task_refusal", check)
    with pytest.raises(SystemExit) as exc:
        orch.cmd_review(_args("both"))
    assert len(env.calls) == 2 and env.calls[0] == "agy"
    ran = env.calls[1]
    assert f"Already run: agy, {ran}." in exc.value.code
    assert set(env.task["last_review_logs"]) == {ran}
    assert f"=== {ran.upper()} REVIEW ===" in capsys.readouterr().out


@pytest.mark.parametrize("reviewer", ["codex", "both"])
def test_ext_agent_refusal_ends_the_review(tmp_path, monkeypatch, reviewer):
    env = Env(tmp_path, monkeypatch)
    env.agy_mode = "refused"
    with pytest.raises(SystemExit) as exc:
        orch.cmd_review(_args(reviewer))
    assert env.calls == ["agy"]  # ext-agent was called, and nothing after it
    assert "refused: external_agents is false for alias 'demo'. Nothing was sent." in exc.value.code


def test_ext_agent_usage_error_does_not_end_the_review(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    env.agy_mode = "usage"
    orch.cmd_review(_args())
    assert env.calls == ["agy", "codex"]
    assert "WARN agy first-check skipped: ext-agent exit 2: usage error" in capsys.readouterr().err


@every_reviewer
def test_prompts_carry_the_rubric_and_no_private_local_text(real_git, tmp_path, monkeypatch, reviewer):
    env = real_git
    wt = _make_repo(tmp_path / "open")
    _set_worktree(env, wt)
    _register(env, {"demo": {"path": str(tmp_path / "open"), "external_agents": True}})
    (wt / "UNTRACKED-MARKER.txt").write_text("private\n")
    _git(wt, "branch", "PRIVATE-REF-MARKER")
    _git(wt, "config", "log.decorate", "full")
    _git(wt, "config", "color.ui", "always")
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
        assert "PRIVATE-REF-MARKER" not in text
        assert "\x1b" not in text
    for name in set(sent) - {"agy"}:
        assert " add x\n" in sent[name]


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


def test_rubric_symlinked_from_outside_the_hub_is_refused(tmp_path, monkeypatch):
    env = Env(tmp_path, monkeypatch)
    private = tmp_path / "home" / ".codex" / "AGENTS.md"
    private.parent.mkdir(parents=True)
    private.write_text("AGENTS-MARKER\n")
    env.rubric_file.unlink()
    env.rubric_file.symlink_to(private)
    with pytest.raises(SystemExit) as exc:
        orch.cmd_review(_args())
    assert "review rubric" in exc.value.code and "outside" in exc.value.code
    assert env.calls == []
    assert env.ledger_ops == []


def test_rubric_ships_with_the_repo():
    assert orch.REVIEW_RUBRIC_FILE == ROOT / "rules" / "review.md"
    assert "read-only code reviewer" in orch._load_review_rubric()


@pytest.mark.parametrize("change", ["second list", "moved", "unreadable", "link points elsewhere"])
def test_repo_list_location_is_checked_again_before_each_reviewer(tmp_path, monkeypatch, capsys, change):
    env = Env(tmp_path, monkeypatch)
    monkeypatch.delenv("ORCH_CONFIG_DIR")
    monkeypatch.setattr(orch.orch_paths, "CHECKOUT", tmp_path)  # so repos_file is the old place
    new = Path(os.environ["HOME"]) / ".config" / "orchestrator" / "repos.json"
    new.parent.mkdir(parents=True)
    other = tmp_path / "other.json"
    shutil.copy2(env.repos_file, other)
    if change == "link points elsewhere":
        env.repos_file.rename(tmp_path / "first.json")
        env.repos_file.symlink_to(tmp_path / "first.json")

    def during():
        if change == "second list":
            shutil.copy2(other, new)
        elif change == "moved":
            env.repos_file.rename(new)
        elif change == "unreadable":
            env.repos_file.chmod(0)
        else:
            env.repos_file.unlink()
            env.repos_file.symlink_to(other)

    if change == "unreadable" and os.geteuid() == 0:
        pytest.skip("root can read everything")
    env.during_agy = during
    with pytest.raises(SystemExit) as exc:
        orch.cmd_review(_args("codex"))
    assert env.calls == ["agy"] and "Refusing external review" in exc.value.code


def test_finished_review_is_shown_when_the_ledger_vanished(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path, monkeypatch)
    finished = orch._run_codex_review

    def codex(*args):
        env.ledger_file.unlink()
        return finished(*args)

    monkeypatch.setattr(orch, "_run_codex_review", codex)
    orch.cmd_review(_args("codex"))
    out = capsys.readouterr()
    assert "APPROVE codex says fine" in out.out and "review not recorded" in out.err
    assert not env.ledger_file.exists()
