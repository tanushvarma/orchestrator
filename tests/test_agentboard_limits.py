import importlib.util
import json
import sys
from datetime import datetime, timezone
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent / "bin"
_l = SourceFileLoader("agentboard_limits_mod", str(HERE / "agentboard"))
_s = importlib.util.spec_from_file_location("agentboard_limits_mod", str(HERE / "agentboard"), loader=_l)
ab = importlib.util.module_from_spec(_s)
sys.modules["agentboard_limits_mod"] = ab
_l.exec_module(ab)

NOW = 1_800_000_000.0
AGY = (
    "Gemini Models\tWeekly Limit Remaining\t0%\t2026-12-13T02:57:18Z\n"
    "Gemini Models\tFive Hour Limit Remaining\tdisabled\t\n"
    "Claude and GPT models\tWeekly Limit Remaining\t75%\t2026-12-16T01:39:06Z\n"
    "Claude and GPT models\tFive Hour Limit Remaining\t40%\t\n"
)


def test_agy_parse_flips_remaining_to_used_and_handles_disabled():
    gem, cg = ab.parse_agy_usage(AGY)
    assert (gem.label, cg.label) == ("Agy Gemini", "Agy Claude+GPT")
    assert gem.week.used == 100.0
    assert gem.week.resets == datetime(2026, 12, 13, 2, 57, 18, tzinfo=timezone.utc).timestamp()
    assert gem.five == "off"
    assert cg.week.used == 25.0
    assert cg.five.used == 60.0 and cg.five.resets is None   # empty reset


def test_agy_parse_ignores_junk_and_bad_values():
    rows = ab.parse_agy_usage("garbage\nGemini Models\tWeekly Limit Remaining\t??\t\n")
    assert len(rows) == 1 and rows[0].week is None


def rl(primary=None, secondary=None):
    return {"primary": primary, "secondary": secondary}


def test_codex_window_mapping():
    row = ab.parse_codex_rate_limits(rl(
        {"used_percent": 12.5, "window_minutes": 300, "resets_at": NOW + 60},
        {"used_percent": 40.0, "window_minutes": 10080, "resets_at": NOW + 600}))
    assert row.five.used == 12.5 and row.week.used == 40.0 and row.other is None
    row = ab.parse_codex_rate_limits(rl({"used_percent": 37.0, "window_minutes": 43200,
                                         "resets_at": NOW + 5}))
    assert row.five is None and row.week is None
    assert row.other.used == 37.0 and row.other.label == "30d" and row.other.resets == NOW + 5


def test_codex_empty_limits_is_none():
    assert ab.parse_codex_rate_limits(rl()) is None
    assert ab.parse_codex_rate_limits(None) is None


def test_codex_limits_tail_reads_newest_rollout(tmp_path):
    d = tmp_path / "2026" / "12" / "10"
    d.mkdir(parents=True)
    ev = {"timestamp": "2026-12-10T18:00:12.645Z",
          "type": "event_msg", "payload": {"type": "token_count", "info": None,
                                           "rate_limits": rl({"used_percent": 9.0,
                                                              "window_minutes": 300,
                                                              "resets_at": NOW})}}
    (d / "rollout-a.jsonl").write_text(json.dumps(ev) + "\n")
    cl = ab.CodexLimits(str(tmp_path))
    (row,) = cl.fetch()
    assert row.five.used == 9.0 and cl.data_ts() > 0


def test_codex_limits_unavailable_without_sessions(tmp_path):
    with pytest.raises(ab.LimitUnavailable):
        ab.CodexLimits(str(tmp_path)).fetch()


# Fake fixture mirroring the observed shape: utilization is 0-100, resets_at ISO-8601.
CLAUDE = {
    "five_hour": {"utilization": 44.0, "resets_at": "2026-12-10T22:50:00.820477+00:00"},
    "seven_day": {"utilization": 7.0, "resets_at": "2026-12-15T11:00:00.820532+00:00"},
    "seven_day_opus": None,
    "seven_day_sonnet": {"utilization": 91.0, "resets_at": "2026-12-15T11:00:00+00:00"},
    "extra_usage": {"is_enabled": False},
}


def test_claude_parse():
    rows = ab.parse_claude_usage(CLAUDE)
    assert [r.label for r in rows] == ["Claude", "  ↳ Sonnet wk"]   # null opus omitted
    assert rows[0].five.used == 44.0 and rows[0].week.used == 7.0
    assert rows[0].five.resets == datetime(2026, 12, 10, 22, 50, 0, 820477,
                                           tzinfo=timezone.utc).timestamp()
    assert rows[1].week.used == 91.0 and rows[1].five is None


def test_claude_parse_missing_windows():
    (row,) = ab.parse_claude_usage({"five_hour": None})
    assert row.five is None and row.week is None


@pytest.mark.parametrize("pct,col", [(0, ab.EMERALD), (69.9, ab.EMERALD), (70, ab.AMBER),
                                     (89.9, ab.AMBER), (90, ab.ROSE), (100, ab.ROSE)])
def test_used_color_thresholds(pct, col):
    assert ab.used_color(pct) == col


@pytest.mark.parametrize("delta,out", [(None, ""), (-5, "now"), (20, "<1m"), (125, "2m"),
                                       (2 * 3600 + 10 * 60, "2h10m"),
                                       (4 * 86400 + 6 * 3600 + 59, "4d6h")])
def test_countdown(delta, out):
    assert ab.fmt_countdown(None if delta is None else NOW + delta, NOW) == out


def test_window_label():
    assert [ab.window_label(m) for m in (43200, 1440, 120, 45, None)] == \
        ["30d", "1d", "2h", "45m", "?"]


def test_claude_expired_token_never_hits_network(monkeypatch):
    monkeypatch.setattr(ab, "read_claude_login", lambda: ("FAKE-TOKEN", NOW - 1))
    monkeypatch.setattr(ab.urllib.request, "urlopen",
                        lambda *a, **k: pytest.fail("network call with expired token"))
    with pytest.raises(ab.LimitUnavailable) as e:
        ab.fetch_claude(now=NOW)
    assert str(e.value) == ab.STALE_LOGIN and "FAKE-TOKEN" not in repr(e.value)


def test_claude_401_maps_to_stale(monkeypatch):
    import urllib.error
    monkeypatch.setattr(ab, "read_claude_login", lambda: ("FAKE-TOKEN", NOW + 999))

    def boom(*a, **k):
        raise urllib.error.HTTPError("u", 401, "no", {}, None)
    monkeypatch.setattr(ab.urllib.request, "urlopen", boom)
    with pytest.raises(ab.LimitUnavailable, match="stale"):
        ab.fetch_claude(now=NOW)


def test_poll_unavailable_becomes_na_row_and_keeps_old_on_error():
    def unavailable():
        raise ab.LimitUnavailable("nope")
    lim = ab.Limits([ab.Provider("X", 10, unavailable)])
    lim.poll_all()
    assert lim.views["X"].rows[0].na == "nope"
    good = [ab.LimitRow("X", five=ab.Win(5))]
    calls = iter([good])

    def flaky():
        try:
            return next(calls)
        except StopIteration:
            raise RuntimeError("secret detail")
    lim = ab.Limits([ab.Provider("X", 10, flaky)])
    lim.poll_all()
    lim.poll_all()
    assert lim.views["X"].rows == good


def render_text(views):
    from rich.console import Console
    con = Console(width=160, record=True, file=open("/dev/null", "w"))
    con.print(ab.render_limits(views, NOW))
    return con.export_text()


def test_render_limits_panel():
    views = [
        ab.ProviderView([ab.LimitRow("Claude", five=ab.Win(44, NOW + 7800),
                                     week=ab.Win(95, NOW + 4 * 86400 + 6 * 3600))], NOW - 100, 60),
        ab.ProviderView([ab.LimitRow("Agy Gemini", five="off", week=None)], NOW, 120),
        ab.ProviderView([ab.na_row("Claude2", ab.STALE_LOGIN)], NOW, 60),
        ab.ProviderView([ab.na_row("Cursor", "(no official API)")], NOW, 1e9),
    ]
    out = render_text(views)
    assert "44%" in out and "2h10m" in out and "95%" in out and "4d6h" in out
    assert "· 1m ago" in out                       # older than its 60s poll interval
    assert "off" in out and "—" in out
    assert "n/a stale — open Claude Code to refresh login" in out
    assert "Cursor" in out and "n/a (no official API)" in out
    assert out.count("ago") == 1


def test_render_without_limits_unchanged_and_with_limits_above_table():
    snap = ab.Snapshot([], NOW - 5, NOW, None, False, 0, 0.0, 0.0, 0)
    from rich.console import Console
    for limits, has in ((None, False), ([ab.ProviderView([ab.na_row("Cursor", "x")], NOW, 1)], True)):
        con = Console(width=170, record=True, file=open("/dev/null", "w"))
        con.print(ab.render(snap, now=NOW, limits=limits))
        out = con.export_text()
        assert ("plan limits" in out) == has
        if has:
            assert out.index("plan limits") < out.index("agent ")
