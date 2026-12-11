import importlib.util
import json
import os
import sys
import time
from datetime import datetime, timezone
from importlib.machinery import SourceFileLoader
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "bin"
_l = SourceFileLoader("agentboard_mod", str(HERE / "agentboard"))
_s = importlib.util.spec_from_file_location("agentboard_mod", str(HERE / "agentboard"), loader=_l)
ab = importlib.util.module_from_spec(_s)
sys.modules["agentboard_mod"] = ab
_l.exec_module(ab)

NOW = 1_800_000_000.0
PRICES = ab.Prices({
    "claude-opus-5-5": {"input_cost_per_token": 5e-6, "output_cost_per_token": 25e-6,
                        "cache_read_input_token_cost": 0.5e-6,
                        "cache_creation_input_token_cost": 6.25e-6,
                        "cache_creation_input_token_cost_above_1hr": 10e-6},
    "gpt-6-luna": {"input_cost_per_token": 1e-6, "output_cost_per_token": 4e-6,
                   "cache_read_input_token_cost": 0.1e-6},
})


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def aline(mid, rid, t, model="claude-opus-5-5", tin=2, cw=100, cr=1000, out=10, h1=0, cwd="/x/proj"):
    return json.dumps({"type": "assistant", "cwd": cwd, "timestamp": iso(t), "requestId": rid,
                       "message": {"id": mid, "model": model, "usage": {
                           "input_tokens": tin, "cache_creation_input_tokens": cw,
                           "cache_read_input_tokens": cr, "output_tokens": out,
                           "cache_creation": {"ephemeral_1h_input_tokens": h1,
                                              "ephemeral_5m_input_tokens": cw - h1}}}}) + "\n"


def mk(tmp_path, hours=5.0, ledger=None):
    cr, cx = tmp_path / "proj", tmp_path / "codex"
    cr.mkdir(exist_ok=True), cx.mkdir(exist_ok=True)
    lp = tmp_path / "ledger.json"
    lp.write_text(json.dumps(ledger if ledger is not None else {}))
    return ab.Board(str(cr), str(cx), str(lp), PRICES, hours=hours, home="/home/u",
                    orch_dir="/home/u/Workspace/orchestrator"), cr, cx


def write(p, text, mtime=NOW):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    os.utime(p, (mtime, mtime))


def test_dedupe_keeps_last(tmp_path):
    b, cr, _ = mk(tmp_path)
    write(cr / "p" / "s1.jsonl",
          aline("m1", "r1", NOW - 60, out=5) + aline("m1", "r1", NOW - 59, out=50)
          + aline("m2", "r2", NOW - 30, out=7))
    (row,) = b.refresh(NOW).rows
    assert row.out == 57 and row.tin == 4


def test_context(tmp_path):
    b, cr, _ = mk(tmp_path)
    write(cr / "p" / "s1.jsonl", aline("m1", "r1", NOW - 60, tin=1, cw=2, cr=3)
          + aline("m2", "r2", NOW - 30, tin=10, cw=200, cr=3000)
          + json.dumps({"type": "assistant", "message": {"id": "s", "model": "<synthetic>",
                        "usage": {"input_tokens": 9}}}) + "\n")
    (row,) = b.refresh(NOW).rows
    assert row.ctx == 3210


def test_cost_claude_5m_vs_1h():
    c = ab.cost_claude(PRICES, "claude-opus-5-5", 100, 1000, 2000, 10_000, 50)
    assert abs(c - (100 * 5e-6 + 1000 * 6.25e-6 + 2000 * 10e-6 + 10_000 * 0.5e-6 + 50 * 25e-6)) < 1e-12
    p2 = ab.Prices({"m": {"input_cost_per_token": 1, "output_cost_per_token": 1,
                          "cache_creation_input_token_cost": 2}})
    assert ab.cost_claude(p2, "m", 0, 1, 1, 0, 0) == 4  # 1h falls back to 5m price


def test_cost_codex():
    c = ab.cost_codex(PRICES, "gpt-6-luna", 1000, 600, 100)
    assert abs(c - (400 * 1e-6 + 600 * 0.1e-6 + 100 * 4e-6)) < 1e-12


def test_unknown_model_none(tmp_path):
    assert ab.cost_claude(PRICES, "claude-nope", 1, 1, 1, 1, 1) is None
    assert ab.cost_codex(PRICES, None, 1, 1, 1) is None
    b, cr, _ = mk(tmp_path)
    write(cr / "p" / "s1.jsonl", aline("m1", "r1", NOW - 5, model="claude-nope"))
    (row,) = b.refresh(NOW).rows
    assert row.cost is None
    assert ab.fmt_cost(row.cost) == "—"


def codex_event(t, total, last_in=500):
    return {"timestamp": iso(t), "type": "event_msg", "payload": {"type": "token_count", "info": {
        "total_token_usage": {"input_tokens": total[0], "cached_input_tokens": total[1],
                              "output_tokens": total[2], "reasoning_output_tokens": 5},
        "last_token_usage": {"input_tokens": last_in}, "model_context_window": 258400}}}


def codex_lines(t, cwd="/w/repo", total=(1000, 600, 100), last_in=500, more=()):
    meta = {"type": "session_meta", "payload": {"id": "cid", "cwd": cwd, "originator": "herder"}}
    tc = {"type": "turn_context", "payload": {"model": "gpt-6-luna"}}
    evs = [codex_event(t, total, last_in)] + [codex_event(t2, tot2) for t2, tot2 in more]
    return "".join(json.dumps(x) + "\n" for x in (meta, tc, *evs))


def codex_path(cx, t):
    d = datetime.fromtimestamp(t)
    return cx / f"{d:%Y}" / f"{d:%m}" / f"{d:%d}" / "rollout-x.jsonl"


def test_labels(tmp_path):
    led = {"t-1": {"task_id": "t-1", "repo": "kaggle-comp", "session_id": "sess-w"}}
    b, cr, cx = mk(tmp_path, ledger={"tasks": led})
    write(cr / "p" / "sess-w.jsonl", aline("a", "a", NOW - 5, cwd="/r"))
    write(cr / "p" / "s2.jsonl", aline("b", "b", NOW - 6, cwd="/r/.worktrees/feat-x/sub"))
    write(cr / "p" / "s3.jsonl", aline("c", "c", NOW - 7, cwd="/home/u/Workspace/orchestrator"))
    write(cr / "p" / "s4.jsonl", aline("d", "d", NOW - 8, cwd="/home/u"))
    write(cr / "p" / "s5.jsonl", aline("e", "e", NOW - 9, cwd="/a/b/foo"))
    write(cr / "p" / "s5" / "subagents" / "agent-1.jsonl", aline("f", "f", NOW - 4))
    write(cr / "p" / "s5" / "subagents" / "agent-1.meta.json",
          json.dumps({"agentType": "web-fetch", "description": "Fetch rules"}))
    write(codex_path(cx, NOW), codex_lines(NOW - 3))
    snap = b.refresh(NOW)
    labels = [r.label for r in snap.rows]
    assert {"worker t-1", "worker feat-x", "orchestrator", "claude ~", "claude foo",
            "↳ web-fetch: Fetch rules", "codex repo"} == set(labels)
    # subagent nested directly under its parent
    i = labels.index("claude foo")
    assert labels[i + 1].startswith("↳")
    cxrow = next(r for r in snap.rows if r.kind == "codex")
    assert cxrow.originator == "herder" and cxrow.ctx == 500 and cxrow.cr == 600 and cxrow.tin == 400
    assert abs(cxrow.cost - ab.cost_codex(PRICES, "gpt-6-luna", 1000, 600, 100)) < 1e-12


def test_codex_totals_clipped_to_window(tmp_path):
    b, _, cx = mk(tmp_path)  # 5h window
    write(codex_path(cx, NOW), codex_lines(NOW - 6 * 3600, total=(1000, 600, 100),
          more=[(NOW - 2 * 3600, (3000, 1600, 300)), (NOW - 60, (4000, 2000, 400))]))
    row = next(r for r in b.refresh(NOW).rows if r.kind == "codex")
    assert (row.tin, row.cr, row.out) == (1600, 1400, 300)      # baseline = 6h-ago snapshot
    assert abs(row.cost - ab.cost_codex(PRICES, "gpt-6-luna", 3000, 1400, 300)) < 1e-12
    assert row.rate == (1000 + 100) / (ab.RATE_WINDOW / 60)     # baseline = 2h-ago snapshot

def test_ledger_flat_format(tmp_path):
    b, cr, _ = mk(tmp_path, ledger={"t-9": {"task_id": "t-9", "session_id": "sx"}})
    write(cr / "p" / "sx.jsonl", aline("a", "a", NOW - 5))
    assert b.refresh(NOW).rows[0].label == "worker t-9"


def test_incremental_partial_line(tmp_path):
    b, cr, _ = mk(tmp_path)
    p = cr / "p" / "s.jsonl"
    l1, l2 = aline("m1", "r1", NOW - 20), aline("m2", "r2", NOW - 10)
    write(p, l1 + l2[:40])
    assert b.refresh(NOW).rows[0].out == 10          # partial line buffered
    off = b.files[str(p)].offset
    with open(p, "a") as f:
        f.write(l2[40:])
    os.utime(p, (NOW, NOW))
    assert b.refresh(NOW).rows[0].out == 20
    assert b.files[str(p)].offset == off + len(l2) - 40  # only appended bytes read


def test_truncation_reset(tmp_path):
    b, cr, _ = mk(tmp_path)
    p = cr / "p" / "s.jsonl"
    write(p, aline("m1", "r1", NOW - 20) + aline("m2", "r2", NOW - 10))
    assert b.refresh(NOW).rows[0].out == 20
    write(p, aline("m3", "r3", NOW - 5, out=3))
    assert b.refresh(NOW).rows[0].out == 3


def test_window_filtering(tmp_path):
    b, cr, cx = mk(tmp_path, hours=1)
    write(cr / "p" / "old.jsonl", aline("a", "a", NOW - 7200), mtime=NOW - 7200)  # mtime outside
    write(cr / "p" / "mixed.jsonl", aline("b", "b", NOW - 7200, out=100) + aline("c", "c", NOW - 60, out=1))
    write(cr / "p" / "stale.jsonl", aline("d", "d", NOW - 7200))  # fresh mtime, old events
    snap = b.refresh(NOW)
    assert [r.session_id for r in snap.rows] == ["mixed"]
    assert snap.rows[0].out == 1 and str(cr / "p" / "old.jsonl") not in b.files


def test_rate_and_live_sort(tmp_path):
    b, cr, _ = mk(tmp_path)
    write(cr / "p" / "a.jsonl", aline("a", "a", NOW - 3000))
    write(cr / "p" / "b.jsonl", aline("b", "b", NOW - 30, tin=0, cw=0, cr=0, out=1000))
    snap = b.refresh(NOW)
    assert [r.session_id for r in snap.rows] == ["b", "a"]
    assert snap.rows[0].rate == 100 and snap.rows[1].rate == 0 and snap.live == 1
    ab.render(snap)  # smoke


def agy_line(step, t, tin=100, cr=1000, out=10, model="gemini-4-neon-medium", typ="PLANNER_RESPONSE"):
    return json.dumps({"step_index": step, "type": typ, "created_at": iso(t)[:19] + "Z", "model": model,
                       "input_tokens": tin, "cache_read_tokens": cr, "output_tokens": out}) + "\n"


def mk_agy(tmp_path, **kw):
    b, cr, cx = mk(tmp_path, **kw)
    root = tmp_path / "agy"
    root.mkdir(exist_ok=True)
    b.agy_root = str(root)
    return b, root, cr


def agy_tr(root, cid):
    return root / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"


def test_agy_window_clipping(tmp_path):
    b, root, _ = mk_agy(tmp_path)
    write(agy_tr(root, "c1"),
          agy_line(1, NOW - 6 * 3600, tin=999, cr=999, out=999)   # outside 5h window
          + agy_line(2, NOW - 3600, tin=10, cr=100, out=1)
          + agy_line(3, NOW - 60, tin=20, cr=300, out=2)
          + agy_line(4, NOW - 30, tin=1, cr=1, out=1, typ="USER_INPUT"))
    (row,) = b.refresh(NOW).rows
    assert row.kind == "agy" and (row.tin, row.cw, row.cr, row.out) == (30, 0, 400, 3)
    assert row.ctx == 320 and row.model == "gemini-4-neon-medium" and row.cost is None
    assert row.rate == (20 + 300 + 2) / (ab.RATE_WINDOW / 60)


def test_agy_outside_window_no_row(tmp_path):
    b, root, _ = mk_agy(tmp_path)
    write(agy_tr(root, "c1"), agy_line(1, NOW - 6 * 3600))
    assert b.refresh(NOW).rows == []


def test_agy_duplicate_step_counted_once(tmp_path):
    b, root, _ = mk_agy(tmp_path)
    write(agy_tr(root, "c1"), agy_line(5, NOW - 60, out=5) + agy_line(5, NOW - 59, out=50)
          + json.dumps({"step_index": 6, "type": "PLANNER_RESPONSE", "input_tokens": 9}) + "\n")
    (row,) = b.refresh(NOW).rows
    assert row.out == 50 and row.tin == 100


def test_agy_labels(tmp_path):
    b, root, _ = mk_agy(tmp_path)
    write(root / "history.jsonl",
          json.dumps({"conversationId": "c1", "workspace": "/x/proj"}) + "\nnot json\n"
          + json.dumps({"conversationId": "c2", "workspace": "/home/u"}) + "\n"
          + json.dumps({"conversationId": "c1", "workspace": "/y/other"}) + "\n")
    for cid in ("c1", "c2", "abcdef123456"):
        write(agy_tr(root, cid), agy_line(1, NOW - 60))
    rows = {r.session_id: r for r in b.refresh(NOW).rows}
    assert rows["c1"].label == "agy other" and rows["c1"].project == "other"
    assert rows["c2"].label == "agy ~" and rows["c2"].project == "~"
    assert rows["abcdef123456"].label == "agy abcdef12"


def test_agy_quota_not_in_cost(tmp_path):
    b, root, cr = mk_agy(tmp_path)
    write(cr / "p" / "s1.jsonl", aline("m1", "r1", NOW - 60))
    write(agy_tr(root, "c1"), agy_line(1, NOW - 30, tin=7, cr=0, out=0))
    snap = b.refresh(NOW)
    claude = next(r for r in snap.rows if r.kind == "claude")
    agy = next(r for r in snap.rows if r.kind == "agy")
    assert snap.total_cost == claude.cost and not snap.cost_partial
    assert snap.total_tokens == claude.tin + claude.cw + claude.cr + claude.out + 7
    assert snap.cost_per_hour == claude.rate_cost * 6.0 and agy.rate_cost is None
    from rich.console import Console
    con = Console(width=200, record=True)
    con.print(ab.render(snap))
    out = con.export_text()
    assert "quota" in out and "not tracked yet" not in out


def test_agy_disabled_by_default(tmp_path):
    b, cr, _ = mk(tmp_path)
    assert b.agy_root is None and b.refresh(NOW).rows == []


# ----------------------------------------------------------------- ask-local runs
def mk_local(tmp_path, **kw):
    b, cr, cx = mk(tmp_path, **kw)
    root = tmp_path / "local"
    root.mkdir(exist_ok=True)
    b.local_root = str(root)
    return b, root, cr


def local_run(root, run_id, t, pin=100, pout=20, caller="claude", cwd="/home/u/Workspace/x",
              status="ok"):
    start = {"ts": t - 5, "event": "start", "run_id": run_id, "pid": 1, "model": "qwen4-35b-a3b",
             "cwd": cwd, "caller": caller, "prompt": "hi"}
    end = {"ts": t, "event": "end", "run_id": run_id, "status": status, "prompt_tokens": pin,
           "completion_tokens": pout, "reply": "yo", "error": ""}
    write(root / "runs" / f"{run_id}.jsonl", json.dumps(start) + "\n" + json.dumps(end) + "\n", t)


def test_local_row(tmp_path):
    b, root, _ = mk_local(tmp_path)
    local_run(root, "r1", NOW - 60)
    (r,) = b.refresh(NOW).rows
    assert r.kind == "local" and r.ctx == r.tin == 100 and r.out == 20
    assert r.cost is None and r.label == "local x" and r.originator == "claude"
    assert r.model == "qwen4-35b-a3b" and r.session_id == "r1"


def test_local_not_in_cost(tmp_path):
    b, root, cr = mk_local(tmp_path)
    write(cr / "p" / "s1.jsonl", aline("m1", "r1", NOW - 60))
    local_run(root, "r1", NOW - 30, pin=7, pout=0)
    snap = b.refresh(NOW)
    claude = next(r for r in snap.rows if r.kind == "claude")
    assert snap.total_cost == claude.cost and not snap.cost_partial
    assert snap.total_tokens == claude.tin + claude.cw + claude.cr + claude.out + 7
    from rich.console import Console
    con = Console(width=200, record=True)
    con.print(ab.render(snap))
    assert "local" in con.export_text()


def test_local_outside_window(tmp_path):
    b, root, _ = mk_local(tmp_path)
    local_run(root, "r1", NOW - 6 * 3600)
    assert b.refresh(NOW).rows == []


def test_local_disabled_by_default(tmp_path):
    b, cr, _ = mk(tmp_path)
    assert b.local_root is None and b.refresh(NOW).rows == []
