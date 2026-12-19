"""gemini-app: the Swift driver type-checks, and the source keeps its no-activation guarantees.

The driver itself is exercised end to end against the real Gemini app (see the PR); these
checks only catch regressions that need no UI.
"""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "tools" / "gemini-app" / "gemini-app.swift"


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("swiftc"), reason="needs macOS swiftc")
def test_swift_source_typechecks():
    r = subprocess.run(["swiftc", "-typecheck", str(SRC)], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr


def test_never_activates_or_reopens_gemini():
    src = SRC.read_text()
    # Calls that bring an app forward or reopen its window must not appear in the driver.
    for banned in ('"AXRaise"', '"AXMain"', '"AXFrontmost"', '"AXFocused"', '"Open App"', "openApplication", "NSWorkspace.shared.open"):
        assert banned not in src, banned
    # The only activate() is the guard handing focus back to the user's previous app.
    assert src.count(".activate(") == 1 and "FRONT_AT_START?.activate()" in src
    # Every AX write goes through the guarded helpers.
    assert src.count("AXUIElementPerformAction(") == 1
    assert src.count("AXUIElementSetAttributeValue(") == 1


def test_wrapper_is_executable():
    assert (ROOT / "bin" / "gemini-app").stat().st_mode & 0o111
