"""gemini-app: the Swift driver builds, its pure logic passes unit tests, the UI lock behaves, and
the source keeps its no-activation guarantees.

The driver itself is exercised end to end against the real Gemini app (tools/gemini-app/TEST.md);
these checks need no Gemini and never touch the screen: no test activates, opens or shows any app.
The visibility gate and write guard are unit tested against a fake state source.
"""
import fcntl
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "gemini-app"
CORE, MAIN = TOOL / "core.swift", TOOL / "main.swift"
WRAPPER = ROOT / "bin" / "gemini-app"

needs_swift = pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("swiftc"), reason="needs macOS swiftc")


def _build_and_run(tmp_path, test_file, *srcs):
    # Top-level statements are only allowed in a file named main.swift.
    main = tmp_path / "main.swift"
    shutil.copy(ROOT / "tests" / test_file, main)
    exe = tmp_path / "t"
    r = subprocess.run(["swiftc", *map(str, srcs), str(main), "-o", str(exe)], capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr
    return subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)


@needs_swift
def test_swift_sources_typecheck():
    r = subprocess.run(["swiftc", "-typecheck", str(CORE), str(MAIN)], capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr


@needs_swift
def test_core_unit(tmp_path):
    r = _build_and_run(tmp_path, "gemini_app_selftest.swift", CORE)
    assert r.returncode == 0 and r.stdout.strip().endswith("OK"), r.stdout + r.stderr


def _run(args, state_dir, timeout_s="1"):
    env = dict(os.environ, GEMINI_APP_DIR=str(state_dir), GEMINI_APP_LOCK_TIMEOUT=timeout_s)
    return subprocess.run([str(WRAPPER), *args], capture_output=True, text=True, env=env, timeout=600)


@needs_swift
def test_lock_contention_times_out(tmp_path):
    with open(tmp_path / "ui.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write("pid 1 test-holder\n")
        f.flush()
        r = _run(["list"], tmp_path)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "STOP: UI lock held for over 1s by pid 1 test-holder" in r.stdout
    assert "waiting for UI lock" in r.stderr


@needs_swift
@pytest.mark.parametrize("bad", ["-1", "nan", "soon"])
def test_bad_lock_timeout_rejected(tmp_path, bad):
    r = _run(["list"], tmp_path, bad)
    assert r.returncode == 2 and "GEMINI_APP_LOCK_TIMEOUT" in r.stdout
    assert not (tmp_path / "ui.lock").exists()  # rejected before the lock


@needs_swift
@pytest.mark.parametrize("argv", [["set-model", "Carbon"], ["set-model", "Neon"], ["set-effort", "High"],
                                  ["read", "--chat", "a"], ["list", "--bogus"], ["frob"]])
def test_bad_args_stop_before_the_lock(tmp_path, argv):
    r = _run(argv, tmp_path)
    assert r.returncode == 2 and r.stdout.startswith("STOP: ")
    assert not (tmp_path / "ui.lock").exists()


@needs_swift
def test_set_model_is_by_hand(tmp_path):
    r = _run(["set-model", "Neon"], tmp_path)
    assert r.returncode == 2 and "cannot change the model" in r.stdout


def test_no_visible_effect_by_construction():
    main, core = MAIN.read_text(), CORE.read_text()
    src = main + core
    assert not (TOOL / "focus.swift").exists() and not (ROOT / "tests" / "gemini_app_guardtest.swift").exists()
    banned = ['"AXRaise"', '"AXMain"', '"AXFrontmost"', '"AXFocused"', '"AXHidden"', '"Open App"', '"AXShowMenu"',
              '"AXCancel"', '"AXPick"', '"AXConfirm"', '"Delete"', '"Close"', "kAXRaiseAction", "kAXMainAttribute",
              "kAXFrontmostAttribute", "kAXFocusedAttribute", "kAXMinimizedAttribute", "kAXHiddenAttribute",
              "kAXShowMenuAction", "kAXPressAction", "openApplication", "NSWorkspace.shared.open", "launchApplication",
              ".activate(", ".unhide(", ".hide(", "osascript", "NSAppleScript", "CGEvent", "open -", "Process()",
              "System Events", "posix_spawn", "system(", "popen(", "AXPopover"]
    for b in banned:
        assert b not in src, b
    # sidebar_toggle is only ever read (to recognise the main window), never pressed.
    for m in re.finditer(r"sidebar_toggle", main):
        assert "ident(" in main[max(0, m.start() - 30):m.start()], main[m.start() - 60:m.end()]
    # Every AX write goes through guarded() -> UIGuard.write, the only attribute written is AXValue,
    # and the only actions are AXPress (default) and AXScrollToVisible.
    assert main.count("AXUIElementPerformAction(") == 1
    assert main.count("AXUIElementSetAttributeValue(") == 1
    assert re.search(r"guarded\(.*?\)\s*\{\s*AXUIElementPerformAction\(", main)
    assert re.search(r"guarded\(.*?\)\s*\{\s*AXUIElementSetAttributeValue\(", main)
    assert "try GUARD.write(" in main
    sets = re.findall(r"\bsetValue\(\s*\w+\s*,\s*(\"[^\"]*\")", main)
    assert sets and set(sets) == {'"AXValue"'}, sets
    actions = set(re.findall(r"\bact\([^()]*?,\s*(\"AX\w+\")\)", main))
    assert actions == {'"AXScrollToVisible"'}, actions
    # The gate runs before the command dispatch, and a failed gate exits 6 with the VISIBLE message.
    # The window is resolved exactly once, the gate checks that window, and every command uses it.
    assert main.index("let WINDOW = mainWindow()\ngate()\n\nswitch inv.cmd") >= 0
    assert len(re.findall(r"\bmainWindow\(\)", main)) == 2, "mainWindow() defined once and called only before the gate"
    assert main.index("func mainWindow()") < main.index("let WINDOW = mainWindow()")
    assert 'VISIBLE_MSG = "VISIBLE: Gemini window is on screen; minimise or hide it"' in core
    assert "EXIT_VISIBLE: Int32 = 6" in core and "print(VISIBLE_MSG); exit(EXIT_VISIBLE)" in main


def test_wrapper_is_executable():
    assert WRAPPER.stat().st_mode & 0o111
