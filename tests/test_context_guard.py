"""bin/context-guard: thresholds, throttling, and what it must ignore."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parent.parent / "bin" / "context-guard"
COMPACTED = {"type": "system", "subtype": "compact_boundary", "isSidechain": False}


def call(tokens, **extra):
    usage = {"input_tokens": 10, "cache_read_input_tokens": tokens - 10}
    return {"type": "assistant", "message": {"usage": usage}, **extra}


def tool_result(size):
    return {"type": "user", "message": {"content": "x" * size}}


@pytest.fixture
def guard(tmp_path):
    """Append entries to one session's transcript, run the hook, return its parsed output."""
    transcript = tmp_path / "t.jsonl"
    transcript.touch()
    base_env = {k: v for k, v in os.environ.items() if not k.startswith("CTX_GUARD_")}
    base_env["TMPDIR"] = str(tmp_path)

    def run(*entries, parallel=1, raw=None, env=None, **fields):
        with transcript.open("a") as f:
            f.writelines(json.dumps(e) + "\n" for e in entries)
        hook = {"session_id": "s", "hook_event_name": "PostToolUse", "transcript_path": str(transcript), **fields}
        procs = [subprocess.Popen([sys.executable, str(GUARD)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, env={**base_env, **(env or {})})
                 for _ in range(parallel)]
        for p in procs:
            p.stdin.write(raw or json.dumps(hook))
            p.stdin.flush()
        results = [p.communicate() for p in procs]
        assert all(p.returncode == 0 for p in procs) and not any(err for _, err in results)
        outs = [json.loads(out) for out, _ in results if out]
        return outs if parallel > 1 else (outs or [None])[0]

    return run


def test_warns_once_per_threshold_then_every_20k(guard):
    fired = [n for n in (199_999, 200_000, 299_999, 300_000, 319_999, 320_000, 330_000) if guard(call(n))]
    assert fired == [200_000, 300_000, 320_000]


@pytest.mark.parametrize("event", ["UserPromptSubmit", "PostToolUse"])
def test_output_shape_and_handoff_instruction(guard, event):
    out = guard(call(305_000), hook_event_name=event)
    assert out["systemMessage"] == "Context 305k/300k"
    assert out["hookSpecificOutput"]["hookEventName"] == event
    text = out["hookSpecificOutput"]["additionalContext"]
    assert "skills/handoff/SKILL.md" in text and "claude --bg" in text


def test_parallel_hooks_warn_once(guard):
    assert len(guard(call(305_000), parallel=8)) == 1


def test_usage_from_before_compaction_is_ignored(guard):
    assert guard(call(305_000), COMPACTED, hook_event_name="UserPromptSubmit") is None


def test_rearms_after_compaction(guard):
    assert guard(call(325_000))
    assert guard(COMPACTED) is None
    assert guard(call(205_000))


def test_rearms_when_context_shrinks_but_stays_over_the_first_threshold(guard):
    assert guard(call(325_000))
    assert guard(call(205_000)) is None
    assert guard(call(305_000))


def test_subagent_activity_is_ignored_and_does_not_use_up_the_warning(guard):
    assert guard(call(50_000), call(500_000, isSidechain=True)) is None
    assert guard(call(310_000), agent_id="a1") is None
    assert guard()


def test_oversized_tool_result_neither_hides_usage_nor_resets_warnings(guard):
    assert guard(call(305_000), tool_result(5_000_000))
    assert guard(tool_result(5_000_000)) is None


def test_bad_input_stays_silent_and_does_not_use_up_the_warning(guard):
    assert guard() is None  # empty transcript
    assert guard(raw="not json") is None
    assert guard(transcript_path="/nope") is None
    assert guard(call(305_000), raw=json.dumps({"session_id": "s"})) is None
    assert guard(env={"CTX_GUARD_STOP": "300k"}) is None
    assert guard({"type": "assistant", "message": {"usage": "odd"}})
