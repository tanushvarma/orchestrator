import importlib.util
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from importlib.machinery import SourceFileLoader
from pathlib import Path

os.environ["TZ"] = "UTC"
time.tzset()

HERE = Path(__file__).resolve().parent.parent / "bin"
_l = SourceFileLoader("focus_mod", str(HERE / "focus"))
_s = importlib.util.spec_from_file_location("focus_mod", str(HERE / "focus"), loader=_l)
fc = importlib.util.module_from_spec(_s)
sys.modules["focus_mod"] = fc
_l.exec_module(fc)


def ts(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=timezone.utc).timestamp()


T0 = ts(2026, 12, 10, 9, 10)
MIN = 60


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


class FakeAdapter:
    def __init__(self):
        self.calls = []
        self.active = None
        self.commit_n = 3
        self.tok = (212_000, 1.8)
        self.live = None
        self.fail_obsidian = False

    def _c(self, *a):
        self.calls.append(a)

    def n(self, name, *rest):
        return sum(1 for c in self.calls if c[0] == name and c[1:len(rest) + 1] == rest)

    def popup(self, kind): self._c("popup", kind)
    def switch_to_chill(self): self._c("chill")
    def music(self, action, uri=None): self._c("music", action)
    def notify(self, title, msg): self._c("notify", msg)
    def active_window(self): return self.active
    def window_context(self): return ("@1", ["/repo"])
    def window_cwds(self, wid): return ["/repo"]
    def commits(self, cwds, start, end): return self.commit_n
    def tokens(self, start, end): return self.tok
    def spawn_token_refresh(self): self._c("spawn")

    def obsidian_append(self, day, line):
        if self.fail_obsidian:
            raise OSError("vault gone")
        self._c("obsidian", day, line)


def make(tmp_path, **cfg):
    clk, ad = Clock(), FakeAdapter()
    c = dict(fc.DEFAULTS, playlist="spotify:playlist:abc", **cfg)
    return fc.Focus(fc.Store(tmp_path), ad, c, clk), clk, ad


def plain(s):
    import re
    return re.sub(r"#\[[^\]]*\]", "", s)


def lines(ad):
    return [c[2] for c in ad.calls if c[0] == "obsidian"]


# ---------------------------------------------------------------- idle / focus
def test_idle_is_empty_string(tmp_path):
    f, clk, ad = make(tmp_path)
    assert f.tick() == ""
    assert ad.calls == []


def test_focus_countdown_status_is_emerald_m_ss(tmp_path):
    f, clk, ad = make(tmp_path)
    assert f.start("fix agy labels")
    clk.t = T0 + 31 * MIN + 18
    out = f.tick()
    assert plain(out) == "🍅 18:42 · fix agy labels "
    assert "#34d399" in out


def test_long_intent_truncated_to_20_with_ellipsis(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("x" * 30)
    assert plain(f.tick()) == "🍅 50:00 · " + "x" * 19 + "… "


def test_start_plays_music_and_override_minutes(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("quick", mins=25)
    assert ad.n("music", "start") == 1
    clk.t = T0 + 5 * MIN
    assert plain(f.tick()).startswith("🍅 20:00")


def test_start_refused_while_active(tmp_path):
    f, clk, ad = make(tmp_path)
    assert f.start("a")
    assert not f.start("b")


def test_live_tokens_shown_and_refresh_spawned_once_when_stale(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 2 * MIN
    f.tick()
    f.tick()
    assert ad.n("spawn") == 1                      # in flight: no second spawn
    f.set_live_tokens(212_000, 1.8)
    assert plain(f.tick()).endswith("· 212k · $1.80 ")
    clk.t = T0 + 4 * MIN                           # stale (>60 s)
    f.tick()
    assert ad.n("spawn") == 2


# ---------------------------------------------------------------- zero / alert / snooze
def test_zero_fires_alert_popup_once(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 50 * MIN + 1
    f.tick()
    f.tick()
    assert ad.n("popup", "alert") == 1
    assert f.phase() == "alert"


def test_ignored_alert_auto_breaks_after_60s(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 50 * MIN + 61
    out = f.tick()
    assert f.phase() == "break"
    assert ad.n("chill") == 1 and ad.n("popup", "key") == 1
    assert plain(out) == "☕ 9:59 · 🍅○○○ "
    assert "#38bdf8" in out


def test_snooze_once_then_auto_break(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 50 * MIN + 10
    f.tick()
    assert f.snooze()
    clk.t += 108
    out = f.tick()
    assert plain(out) == "🍅 +3:12 snooze " and "#fbbf24" in out
    assert not f.snooze()
    clk.t = T0 + 50 * MIN + 10 + 5 * MIN + 1
    f.tick()
    assert f.phase() == "break"


def test_snooze_not_available_outside_alert(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    assert not f.snooze()


def test_break_now_from_alert(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 50 * MIN + 10
    f.tick()
    assert f.take_break()
    assert f.phase() == "break" and ad.n("chill") == 1


# ---------------------------------------------------------------- break end / verdicts
def finish_pomodoro(f, clk, mins=50, wait_break=True):
    f.start("a", mins=mins)
    clk.t += mins * MIN + 61
    f.tick()
    if wait_break:
        clk.t += 10 * MIN
        f.tick()


def test_break_end_goes_to_blinking_done_notifies_once_logs_rested(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("fix agy labels")
    clk.t = T0 + 50 * MIN + 61 + 10 * MIN
    out = f.tick()
    f.tick()
    assert f.phase() == "done"
    assert plain(out) == "☕ done · prefix+F "
    assert "blink" in out and "#fbbf24" in out
    assert ad.n("notify") == 1
    assert ad.n("music", "pause") == 1
    assert lines(ad) == ["- 09:10–10:00 🍅 fix agy labels · 3 commits · 212k · $1.80 · rested"]
    assert f.last_intent() == "fix agy labels"


def test_skip_break_logs_skipped(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 50 * MIN + 61
    f.tick()
    assert f.skip_break()
    assert lines(ad)[0].endswith("· skipped")
    assert f.phase() == "done"


def test_done_dismiss_goes_idle_with_streak(tmp_path):
    f, clk, ad = make(tmp_path)
    finish_pomodoro(f, clk)
    assert f.dismiss()
    assert plain(f.tick()) == "🍅 "
    assert f.start("b")


def test_cheating_over_60s_in_work_window_dims_tomato(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 50 * MIN + 61
    f.tick()
    ad.active = "chill"
    for _ in range(6):
        clk.t += 5
        f.tick()
    assert plain(f.tick()).startswith("☕")
    ad.active = "agents"
    out = ""
    for _ in range(13):                              # 65 s in a Work Window
        clk.t += 5
        out = f.tick()
    assert plain(out) == "☕ 8:24 · you're cheating "
    assert "#fb7185" in out
    ad.active = "chill"
    clk.t = T0 + 50 * MIN + 61 + 10 * MIN + 1
    f.tick()
    assert lines(ad)[0].endswith("◐ a · 3 commits · 212k · $1.80 · cheated")
    f.dismiss()
    assert plain(f.tick()) == "◐ "


def test_usage_and_chill_windows_do_not_count(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 50 * MIN + 61
    f.tick()
    for w in ("chill", "usage", None):
        ad.active = w
        for _ in range(20):
            clk.t += 5
            f.tick()
    clk.t = T0 + 50 * MIN + 61 + 10 * MIN + 1
    f.tick()
    assert lines(ad)[0].endswith("· rested")


def test_cheating_exactly_60s_is_rested(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 50 * MIN + 61
    f.tick()
    ad.active = "agents"
    for _ in range(12):
        clk.t += 5
        f.tick()
    ad.active = None
    clk.t = T0 + 50 * MIN + 61 + 10 * MIN + 1
    f.tick()
    assert lines(ad)[0].endswith("· rested")


def test_detached_time_is_not_credited_as_cheating(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 50 * MIN + 61
    f.tick()
    ad.active = "agents"
    clk.t += 5 * MIN                                  # slept: one tick only
    f.tick()
    clk.t = T0 + 50 * MIN + 61 + 10 * MIN + 1
    ad.active = None
    f.tick()
    assert lines(ad)[0].endswith("· rested")


# ---------------------------------------------------------------- abandon
def test_abandon_logs_minutes_no_tomato_idle_no_break(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("fix agy labels")
    clk.t = T0 + 38 * MIN + 20
    assert f.abandon()
    assert f.phase() == "idle"
    assert lines(ad) == ["- 09:10–09:48 ✗ fix agy labels @38m · 3 commits · 212k · $1.80"]
    assert ad.n("music", "pause") == 1
    assert ad.n("chill") == 0
    assert f.tick() == ""                          # no tomato in streak


def test_abandon_done_note(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t += 10 * MIN
    f.abandon(done="partial")
    assert lines(ad)[0].endswith("@10m · 3 commits · 212k · $1.80 · done: partial")


def test_abandon_refused_after_zero_and_in_break(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 50 * MIN + 5
    f.tick()
    assert not f.abandon()
    f.take_break()
    assert not f.abandon()


def test_abandon_does_not_advance_long_break_count(tmp_path):
    f, clk, ad = make(tmp_path)
    for i in range(3):
        finish_pomodoro(f, clk)
        f.dismiss()
    f.start("x")
    clk.t += 5 * MIN
    f.abandon()
    f.start("y")
    clk.t += 50 * MIN + 61
    f.tick()
    s = f.snapshot()
    assert s["cur"]["break_end"] - s["cur"]["break_start"] == 25 * MIN   # 4th Completed


def test_third_completed_gets_short_break(tmp_path):
    f, clk, ad = make(tmp_path)
    for i in range(2):
        finish_pomodoro(f, clk)
        f.dismiss()
    f.start("x")
    clk.t += 50 * MIN + 61
    f.tick()
    s = f.snapshot()
    assert s["cur"]["break_end"] - s["cur"]["break_start"] == 10 * MIN


# ---------------------------------------------------------------- focus day
def test_focus_day_boundary_is_4am():
    cfg = fc.DEFAULTS
    assert fc.day_of(ts(2026, 12, 10, 3, 59), cfg) == "2026-12-09"
    assert fc.day_of(ts(2026, 12, 10, 4, 0), cfg) == "2026-12-10"


def test_day_assigned_by_start_and_new_day_resets_streak(tmp_path):
    f, clk, ad = make(tmp_path)
    clk.t = ts(2026, 12, 10, 3, 30)
    f.start("late night")
    clk.t = ts(2026, 12, 10, 4, 21)
    f.tick()
    clk.t = ts(2026, 12, 10, 4, 40)
    f.tick()
    assert lines(ad)[0].startswith("- 03:30–04:20")
    assert [c for c in ad.calls if c[0] == "obsidian"][0][1] == "2026-12-09"
    f.dismiss()
    assert f.tick() == ""                          # 2026-12-10 has no tomato yet


def test_long_break_count_resets_each_focus_day(tmp_path):
    f, clk, ad = make(tmp_path)
    for i in range(3):
        finish_pomodoro(f, clk)
        f.dismiss()
    clk.t = ts(2026, 12, 11, 9, 0)
    f.start("new day")
    clk.t += 50 * MIN + 61
    f.tick()
    s = f.snapshot()
    assert s["cur"]["break_end"] - s["cur"]["break_start"] == 10 * MIN


def test_idle_streak_of_today(tmp_path):
    f, clk, ad = make(tmp_path)
    finish_pomodoro(f, clk)
    f.dismiss()
    out = f.tick()
    assert plain(out) == "🍅 " and "#64748b" in out


# ---------------------------------------------------------------- edit
def test_edit_intent(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    assert f.edit_intent("better")
    assert plain(f.tick()) == "🍅 50:00 · better "


def test_intent_hash_escaped_for_tmux(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("fix #12")
    assert "fix ##12" in f.tick()


# ---------------------------------------------------------------- catch-up
def test_catch_up_after_long_sleep_fires_each_once_in_order(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 5 * 3600
    out = f.tick()
    f.tick()
    assert f.phase() == "done" and plain(out) == "☕ done · prefix+F "
    assert ad.n("notify") == 1 and len(lines(ad)) == 1
    assert ad.n("popup", "alert") == 0 and ad.n("chill") == 0   # stale: not worth showing
    assert ad.n("music", "pause") == 1


def test_catch_up_timestamps_are_as_if_ticked_on_time(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 50 * MIN + 61 + 3 * MIN
    f.tick()
    c = f.snapshot()["cur"]
    assert c["break_start"] == T0 + 50 * MIN + 60
    assert c["break_end"] == c["break_start"] + 10 * MIN
    assert ad.n("chill") == 1 and ad.n("popup", "key") == 1 and ad.n("popup", "alert") == 0


def test_concurrent_ticks_fire_exactly_once(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t = T0 + 50 * MIN + 5
    barrier = threading.Barrier(8)

    def go():
        barrier.wait()
        f.tick()
    ts_ = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts_]
    [t.join() for t in ts_]
    assert ad.n("popup", "alert") == 1
    clk.t = T0 + 5 * 3600
    ts_ = [threading.Thread(target=go) for _ in range(8)]
    barrier = threading.Barrier(8)
    [t.start() for t in ts_]
    [t.join() for t in ts_]
    assert ad.n("notify") == 1 and len(lines(ad)) == 1


# ---------------------------------------------------------------- robustness / music
def test_corrupt_state_file_recovers(tmp_path):
    f, clk, ad = make(tmp_path)
    (tmp_path / "state.json").write_text("{not json")
    assert f.tick() == ""
    assert f.start("a")


def test_obsidian_failure_is_queued_and_retried(tmp_path):
    f, clk, ad = make(tmp_path)
    ad.fail_obsidian = True
    f.start("a")
    clk.t = T0 + 5 * 3600
    f.tick()
    assert lines(ad) == []
    ad.fail_obsidian = False
    f.tick()
    assert len(lines(ad)) == 1
    f.tick()
    assert len(lines(ad)) == 1


def test_music_toggle_and_next(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    f.music_toggle()
    assert ad.n("music", "pause") == 1
    f.music_toggle()
    assert ad.n("music", "play") == 1
    f.music_next()
    assert ad.n("music", "next") == 1


def test_menu_options_by_phase():
    keys = lambda ph, **k: [x[0] for x in fc.menu_for(ph, **k)]
    assert keys("idle")[0] == "i" and keys("done")[0] == "i"
    assert keys("focus")[:3] == ["a", "s", "e"]
    assert keys("alert", snoozed=False)[:2] == ["b", "s"]
    assert keys("alert", snoozed=True)[:1] == ["b"]
    assert keys("break")[0] == "s"
    for ph in ("idle", "focus", "break"):
        assert "m" in keys(ph) and "n" in keys(ph)


def test_parse_intent_with_minutes():
    assert fc.parse_intent("fix bug 25") == ("fix bug", 25)
    assert fc.parse_intent("fix bug") == ("fix bug", None)
    assert fc.parse_intent("25") == ("25", None)


# ================================================================ step 2: adapter
def test_obsidian_creates_note_and_heading(tmp_path):
    fc.append_focus_line(tmp_path, "2026-12-10", "- a")
    assert (tmp_path / "2026-12-10.md").read_text() == "## Focus\n- a\n"


def test_obsidian_adds_heading_without_touching_existing_lines(tmp_path):
    note = tmp_path / "2026-12-10.md"
    orig = "# Thursday\n\nsome  trailing  \n- [ ] todo\n"
    note.write_text(orig)
    fc.append_focus_line(tmp_path, "2026-12-10", "- a")
    new = note.read_text()
    assert new.startswith(orig) and new.endswith("## Focus\n- a\n")


def test_obsidian_appends_inside_existing_section_before_next_heading(tmp_path):
    note = tmp_path / "2026-12-10.md"
    orig = ["# Day\n", "## Focus\n", "- first\n", "\n", "## Journal\n", "dear diary\n"]
    note.write_text("".join(orig))
    fc.append_focus_line(tmp_path, "2026-12-10", "- second")
    got = note.read_text().splitlines(keepends=True)
    assert got == ["# Day\n", "## Focus\n", "- first\n", "- second\n", "\n", "## Journal\n", "dear diary\n"]
    for l in orig:                                   # never rewrites a user line
        assert l in got


def test_obsidian_handles_missing_trailing_newline_and_is_idempotent(tmp_path):
    note = tmp_path / "2026-12-10.md"
    note.write_text("## Focus\n- first")
    fc.append_focus_line(tmp_path, "2026-12-10", "- second")
    fc.append_focus_line(tmp_path, "2026-12-10", "- second")
    assert note.read_text() == "## Focus\n- first\n- second\n"


def test_vault_resolution_default_and_override(tmp_path):
    v = tmp_path / "Notes"
    v.mkdir(parents=True)
    assert fc.resolve_vault({"vault": ""}, home=tmp_path) == v
    assert fc.resolve_vault({"vault": str(tmp_path)}, home=tmp_path) == tmp_path
    assert fc.resolve_vault({"vault": ""}, home=tmp_path / "nope") is None


def test_config_defaults_file_and_env_override(tmp_path):
    cfgf = tmp_path / "c.toml"
    cfgf.write_text('playlist = "spotify:playlist:zzz"\nfocus_minutes = 30\n')
    env = {"FOCUS_CONFIG": str(cfgf), "FOCUS_VAULT": "/tmp/v", "FOCUS_STATE_DIR": str(tmp_path / "st")}
    cfg = fc.load_config(env)
    assert cfg["playlist"] == "spotify:playlist:zzz" and cfg["focus_minutes"] == 30
    assert cfg["vault"] == "/tmp/v" and cfg["break_minutes"] == 10
    assert fc.state_dir(env) == tmp_path / "st"
    env["FOCUS_NOTES_DIR"] = "/tmp/n"
    assert fc.load_config(env)["vault"] == "/tmp/n"


class Recorder:
    def __init__(self, out=""):
        self.cmds, self.out = [], out

    def __call__(self, cmd, **k):
        self.cmds.append(cmd)
        return 0, self.out(cmd) if callable(self.out) else self.out


CLIENTS = "100\t/dev/ttys001\tmain\t@3\tagents\n250\t/dev/ttys002\tdevmux\t@7\tchill\n"


def sysad(out="", **cfg):
    rec = Recorder(out)
    popens = []
    ad = fc.SysAdapter(dict(fc.DEFAULTS, playlist="spotify:playlist:PL1", **cfg), run=rec,
                       popen=lambda cmd: popens.append(cmd), self_path="/x/focus",
                       which=lambda n: "/usr/bin/" + n)
    return ad, rec, popens


def test_active_window_is_most_recently_active_client():
    ad, rec, _ = sysad(CLIENTS)
    assert ad.active_window() == "chill"
    assert ad.window_context()[0] == "@7"


def test_no_client_means_no_active_window():
    ad, rec, _ = sysad("")
    assert ad.active_window() is None


def test_popup_targets_latest_client_without_blocking():
    ad, rec, popens = sysad(CLIENTS)
    ad.popup("alert")
    ad.popup("key")
    assert popens[0][:5] == ["tmux", "display-popup", "-c", "/dev/ttys002", "-E"]
    assert popens[0][-1] == "/x/focus popup alert"
    assert popens[1][-1] == "/x/focus key"


def test_switch_to_chill_selects_window_in_client_session():
    ad, rec, _ = sysad(CLIENTS)
    ad.switch_to_chill()
    assert ["tmux", "select-window", "-t", "devmux:chill"] in rec.cmds


def test_music_commands_and_graceful_when_missing():
    ad, rec, _ = sysad()
    ad.music("start", "spotify:playlist:PL1")
    ad.music("pause")
    ad.music("play")
    ad.music("next")
    flat = [" ".join(c) for c in rec.cmds]
    assert flat == ["spotify_player playback start context --id PL1 playlist",
                    "spotify_player playback pause", "spotify_player playback play",
                    "spotify_player playback next"]
    ad2 = fc.SysAdapter(dict(fc.DEFAULTS), run=rec, popen=None, self_path="x", which=lambda n: None)
    n = len(rec.cmds)
    ad2.music("pause")
    assert len(rec.cmds) == n


def test_notify_uses_osascript_and_escapes_quotes():
    ad, rec, _ = sysad()
    ad.notify("Focus", 'say "hi"')
    assert rec.cmds[0][0] == "osascript"
    assert '\\"hi\\"' in rec.cmds[0][2]


def test_commits_counted_across_repos_deduped(tmp_path):
    import subprocess
    def git(*a, cwd, **env):
        subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True,
                       env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t", **env})
    r1, r2 = tmp_path / "r1", tmp_path / "r2"
    for r in (r1, r2):
        r.mkdir()
        git("init", "-q", cwd=r)
        git("config", "user.email", "t@t", cwd=r)
    (r1 / "sub").mkdir()
    for i, (r, when) in enumerate([(r2, T0 - 9999), (r1, T0 + 60), (r1, T0 + 120), (r2, T0 + 180)]):
        d = f"{int(when)} +0000"
        git("commit", "-q", "--allow-empty", "-m", f"c{i}", cwd=r, GIT_AUTHOR_DATE=d, GIT_COMMITTER_DATE=d)
    ad = fc.SysAdapter(dict(fc.DEFAULTS))
    n = ad.commits([str(r1), str(r1 / "sub"), str(r2), str(tmp_path / "gone")], T0, T0 + 3000)
    assert n == 3


def test_adapter_obsidian_append_writes_to_vault(tmp_path):
    ad = fc.SysAdapter(dict(fc.DEFAULTS, vault=str(tmp_path)))
    ad.obsidian_append("2026-12-10", "- x")
    assert (tmp_path / "2026-12-10.md").read_text() == "## Focus\n- x\n"
    bad = fc.SysAdapter(dict(fc.DEFAULTS, vault=str(tmp_path / "missing")))
    import pytest
    with pytest.raises(OSError):
        bad.obsidian_append("2026-12-10", "- x")


def test_cli_tick_with_temp_state(tmp_path):
    import subprocess
    env = {**os.environ, "FOCUS_STATE_DIR": str(tmp_path), "FOCUS_CONFIG": str(tmp_path / "none.toml"),
           "FOCUS_VAULT": str(tmp_path)}
    run = lambda *a: subprocess.run([sys.executable, str(HERE / "focus"), *a], env=env,
                                    capture_output=True, text=True)
    assert run("tick").stdout.strip() == ""
    assert run("start", "ship", "it", "25").returncode == 0
    out = run("tick").stdout
    assert "🍅 25:0" in out or "🍅 24:5" in out
    assert "ship it" in out


# ================================================================ step 3: chill panes + popup UI
def test_bonsai_plan_seed_fixed_per_day_stage_grows_per_tomato():
    p0 = fc.bonsai_plan(0, 0, "2026-12-10", installed=True)
    p2 = fc.bonsai_plan(2, 0, "2026-12-10", installed=True)
    p2b = fc.bonsai_plan(2, 0, "2026-12-10", installed=True)
    other = fc.bonsai_plan(2, 0, "2026-12-11", installed=True)
    arg = lambda p, flag: p[1][p[1].index(flag) + 1]
    assert p0[0] == "cbonsai" and p2 == p2b
    assert arg(p0, "-s") == arg(p2, "-s") == "20261210" and arg(other, "-s") == "20261211"
    assert int(arg(p0, "-L")) < int(arg(p2, "-L")) <= int(arg(fc.bonsai_plan(9, 0, "2026-12-10", True), "-L"))


def test_bonsai_cheated_adds_withered_leaves():
    ok = fc.bonsai_plan(3, 0, "2026-12-10", True)[1]
    bad = fc.bonsai_plan(3, 2, "2026-12-10", True)[1]
    leaves = lambda a: a[a.index("-c") + 1].split(",")
    assert len(leaves(bad)) > len(leaves(ok)) or leaves(bad) != leaves(ok)
    assert "." in leaves(bad) and "." not in leaves(ok)


def test_bonsai_new_focus_day_is_sapling_and_fallback_when_missing():
    kind, art = fc.bonsai_plan(0, 0, "2026-12-11", installed=False)
    assert kind == "text" and "sapling" in art
    kind, art = fc.bonsai_plan(3, 1, "2026-12-11", installed=False)
    assert kind == "text" and "withered" in art and "sapling" not in art


def test_recap_renders_day_summary(tmp_path):
    f, clk, ad = make(tmp_path)
    finish_pomodoro(f, clk)
    f.dismiss()
    f.start("ship focus loop")
    clk.t += 20 * MIN
    f.tick()
    s = f.snapshot()
    out = fc.render_recap(s, f.cfg, clk.t)
    assert "2026-12-10" in out
    assert "ship focus loop" in out
    assert "🍅" in out
    assert "3 commits" in out and "212k" in out and "$1.80" in out
    assert "streak" in out.lower() and "1 day" in out
    assert "next" in out.lower() and "break" in out.lower()


def test_recap_idle_empty_day(tmp_path):
    f, clk, ad = make(tmp_path)
    out = fc.render_recap(f.snapshot(), f.cfg, clk.t)
    assert "no pomodoros yet" in out and "prefix+F" in out


class Io:
    def __init__(self, keys=(), lines=()):
        self.keys, self.lines, self.out, self.prefills = list(keys), list(lines), [], []

    def key(self, timeout=None): return self.keys.pop(0) if self.keys else ""
    def line(self, prompt, prefill=""):
        self.prefills.append(prefill)
        return self.lines.pop(0)
    def show(self, text): self.out.append(text)


def test_key_idle_prompts_intent_with_minutes(tmp_path):
    f, clk, ad = make(tmp_path)
    fc.key_flow(f, Io(keys=["i"], lines=["write tests 25"]))
    s = f.snapshot()
    assert s["phase"] == "focus" and s["cur"]["intent"] == "write tests" and s["cur"]["dur"] == 25 * MIN


def test_key_after_break_prefills_last_intent_and_empty_dismisses(tmp_path):
    f, clk, ad = make(tmp_path)
    finish_pomodoro(f, clk)
    io = Io(keys=["i"], lines=[""])
    fc.key_flow(f, io)
    assert io.prefills == ["a"] and f.phase() == "idle"


def test_key_focus_abandon_with_done_note_and_edit(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    fc.key_flow(f, Io(keys=["e"], lines=["b"]))
    assert f.snapshot()["cur"]["intent"] == "b"
    clk.t += 5 * MIN
    fc.key_flow(f, Io(keys=["a", "p"]))
    assert f.phase() == "idle" and lines(ad)[0].endswith("done: partial")


def test_key_break_skip_and_music(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t += 50 * MIN + 61
    fc.key_flow(f, Io(keys=["m"]))
    assert ad.n("music", "pause") == 1
    fc.key_flow(f, Io(keys=["n"]))
    assert ad.n("music", "next") == 1
    fc.key_flow(f, Io(keys=["s"]))
    assert f.phase() == "done" and lines(ad)[0].endswith("skipped")


def test_alert_popup_break_snooze_and_timeout_does_nothing(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("a")
    clk.t += 50 * MIN + 5
    f.tick()
    fc.alert_flow(f, Io(keys=[""]))                  # timeout: nothing; tick auto-breaks later
    assert f.phase() == "alert"
    fc.alert_flow(f, Io(keys=["s"]))
    assert f.phase() == "snooze"
    f2, clk2, ad2 = make(tmp_path / "b")
    f2.start("a")
    clk2.t += 50 * MIN + 5
    f2.tick()
    fc.alert_flow(f2, Io(keys=["b"]))
    assert f2.phase() == "break"


def test_tokens_via_agentboard_readers(tmp_path, monkeypatch):
    proj = tmp_path / "claude" / "proj"
    proj.mkdir(parents=True)
    def rec(t, i):
        return json.dumps({"type": "assistant", "timestamp": datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                           "requestId": f"r{i}", "cwd": "/repo",
                           "message": {"id": f"m{i}", "model": "claude-x",
                                       "usage": {"input_tokens": 100, "output_tokens": 50,
                                                 "cache_read_input_tokens": 1000}}})
    f = proj / "s1.jsonl"
    f.write_text("\n".join([rec(T0 - 600, 0), rec(T0 + 60, 1), rec(T0 + 120, 2)]) + "\n")
    os.utime(f, (T0 + 130, T0 + 130))
    monkeypatch.setenv("AGENTBOARD_CLAUDE_ROOT", str(tmp_path / "claude"))
    monkeypatch.setenv("AGENTBOARD_CODEX_ROOT", str(tmp_path / "codex"))
    monkeypatch.setenv("AGENTBOARD_AGY_ROOT", str(tmp_path / "agy"))
    monkeypatch.setenv("AGENTBOARD_LEDGER", str(tmp_path / "ledger.json"))
    monkeypatch.setenv("AGENTBOARD_CACHE", str(tmp_path / "cache"))
    tokens, cost = fc.SysAdapter(dict(fc.DEFAULTS)).tokens(T0, T0 + 300)
    assert tokens == 2 * 1150 and cost is None      # the pre-span record is excluded; no price table


# ---------------------------------------------------------------- tick padding
def test_tick_nonempty_ends_with_single_trailing_space(tmp_path):
    f, clk, ad = make(tmp_path)
    f.start("pad")
    out = f.tick()
    assert out.endswith("#[default] ") and not out.endswith("  ")


def test_tick_empty_has_no_padding(tmp_path):
    f, clk, ad = make(tmp_path)
    assert f.tick() == ""
