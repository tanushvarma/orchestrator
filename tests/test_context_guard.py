"""bin/context-guard: thresholds, throttling, and what it must ignore."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

GUARD = Path(__file__).resolve().parent.parent / "bin" / "context-guard"


@pytest.fixture
def guard(tmp_path):
    transcript = tmp_path / "t.jsonl"
    env = {k: v for k, v in os.environ.items() if not k.startswith("CTX_GUARD_")}
    env["TMPDIR"] = str(tmp_path)

    def run(tokens=None, event="PostToolUse", after=(), raw=None, **extra):
        if tokens is not None:
            usage = {"input_tokens": 10, "cache_read_input_tokens": tokens - 10}
            entries = [{"message": {"usage": usage}}, *after]
            transcript.write_text("".join(json.dumps(e) + "\n" for e in entries))
        hook = {"session_id": "s", "hook_event_name": event, "transcript_path": str(transcript), **extra}
        r = subprocess.run([sys.executable, str(GUARD)], input=raw or json.dumps(hook),
                           capture_output=True, text=True, env=env)
        assert (r.returncode, r.stderr) == (0, "")
        return json.loads(r.stdout) if r.stdout else None

    return run


def test_warns_once_per_threshold_then_every_20k(guard):
    fired = [n for n in (79_999, 80_000, 119_999, 120_000, 139_999, 140_000, 150_000) if guard(n)]
    assert fired == [80_000, 120_000, 140_000]


def test_rearms_after_context_shrinks(guard):
    assert guard(130_000)
    assert guard(30_000) is None
    assert guard(85_000)


@pytest.mark.parametrize("event", ["UserPromptSubmit", "PostToolUse"])
def test_output_shape_and_handoff_instruction(guard, event):
    out = guard(125_000, event=event)
    assert out["systemMessage"] == "Context 125k/120k"
    assert out["hookSpecificOutput"]["hookEventName"] == event
    assert "/handoff" in out["hookSpecificOutput"]["additionalContext"]


def test_subagent_call_is_ignored_and_does_not_use_up_the_warning(guard):
    assert guard(130_000, agent_id="a1") is None
    assert guard(130_000)


def test_sidechain_usage_is_ignored(guard):
    assert guard(50_000, after=[{"isSidechain": True, "message": {"usage": {"input_tokens": 500_000}}}]) is None


def test_finds_usage_behind_a_large_tool_result(guard):
    assert guard(90_000, after=[{"message": {"content": "x" * 1_000_000}}])


def test_bad_input_stays_silent(guard):
    assert guard(raw="not json") is None
    assert guard(transcript_path="/nope") is None
