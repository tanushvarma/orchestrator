"""Keeps every test away from the real home folder and the real orchestrator state.

The environment is set when this file loads, because test modules load the tools at import time and
the tools work out their folders then. The audit hook is the backstop: it stops the test run from
opening or changing the real config and state, and from starting a real tool without the temp folders.
"""

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REAL_HOME = os.path.realpath(os.path.expanduser("~"))


def _real_checkout() -> Path:
    """The main checkout, found without the code under test."""
    git = ROOT / ".git"
    if git.is_file():
        gitdir = ROOT / git.read_text().removeprefix("gitdir:").strip()
        return (gitdir / (gitdir / "commondir").read_text().strip()).resolve().parent
    return ROOT


PROTECTED = tuple(
    os.path.realpath(p)
    for p in (
        f"{REAL_HOME}/.config/orchestrator",
        f"{REAL_HOME}/.local/state/orchestrator",
        _real_checkout() / "state",
        _real_checkout() / "repos.json",
        ROOT / "state",
        ROOT / "repos.json",
    )
)
WATCHED = {"open", "os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.symlink", "os.link", "os.listdir", "os.scandir"}
TOOLS = {str(ROOT / "bin" / name) for name in ("orch", "orch-hud", "ask-local", "agentboard", "focus")}


def _guard(event: str, args: tuple) -> None:
    if event in WATCHED:
        for arg in args[:2]:
            # A relative name may belong to a directory handle (shutil.rmtree), so it says nothing.
            if isinstance(arg, (str, bytes, os.PathLike)) and os.path.isabs(arg):
                path = os.path.realpath(os.fsdecode(arg))
                if any(path == p or path.startswith(p + os.sep) for p in PROTECTED):
                    raise RuntimeError(f"test touched the real orchestrator files: {event} {path}")
    elif event == "subprocess.Popen":
        _, argv, _, env = args
        argv = [argv] if isinstance(argv, (str, bytes, os.PathLike)) else argv
        env = os.environ if env is None else env
        if TOOLS & {os.path.realpath(os.fsdecode(a)) for a in argv}:
            if not (env.get("ORCH_STATE_DIR") and env.get("ORCH_CONFIG_DIR")):
                raise RuntimeError(f"test started a real tool without temp folders: {argv}")
            if os.path.realpath(env.get("HOME") or REAL_HOME) == REAL_HOME:
                raise RuntimeError(f"test started a real tool with the real HOME: {argv}")


_session = tempfile.TemporaryDirectory(prefix="orch-tests-")
os.environ.update(
    HOME=f"{_session.name}/home",
    ORCH_CONFIG_DIR=f"{_session.name}/config",
    ORCH_STATE_DIR=f"{_session.name}/state",
    # Build caches only: gemini-app would otherwise compile again for every test.
    XDG_CACHE_HOME=os.environ.get("XDG_CACHE_HOME") or f"{REAL_HOME}/.cache",
)
os.mkdir(os.environ["HOME"])
sys.addaudithook(_guard)


@pytest.fixture(autouse=True)
def _isolated_orchestrator(tmp_path_factory, monkeypatch):
    base = tmp_path_factory.mktemp("isolated")
    (base / "home").mkdir()
    monkeypatch.setenv("HOME", str(base / "home"))
    monkeypatch.setenv("ORCH_CONFIG_DIR", str(base / "config"))
    monkeypatch.setenv("ORCH_STATE_DIR", str(base / "state"))
