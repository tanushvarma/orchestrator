"""Keeps every test away from the real home folder and the real orchestrator state.

The environment is set when this file loads, because test modules load the tools at import time and
the tools work out their folders then. The audit hook is the backstop: it stops a test from opening
or changing the real config and state, and from starting a tool that could reach them.
"""

import fcntl
import os
import shutil
import signal
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
# pytest-xdist workers inherit the temp HOME that the main process sets below, so it passes the real one on.
REAL_HOME = os.environ.setdefault("TESTS_REAL_HOME", os.path.realpath(os.path.expanduser("~")))
TEMP = os.path.realpath(tempfile.gettempdir())


def _real_checkout(root: Path = ROOT) -> Path:
    """The main checkout, found without the code under test."""
    git = root / ".git"
    if git.is_file():
        git_dir = root / git.read_text().removeprefix("gitdir:").strip()
        if (git_dir / "commondir").is_file():  # missing in a submodule or with a separate git dir
            return (git_dir / (git_dir / "commondir").read_text().strip()).resolve().parent
    return root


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
# Audit event -> (index of a path, index of the folder handle it may be relative to) pairs.
WATCHED = {
    "open": ((0, None),),
    "os.listdir": ((0, None),),
    "os.scandir": ((0, None),),
    "os.chmod": ((0, 2),),
    "os.mkdir": ((0, 2),),
    "os.remove": ((0, 1),),
    "os.rmdir": ((0, 1),),
    "os.rename": ((0, 2), (1, 3)),
    "os.link": ((0, 2), (1, 3)),
    "os.symlink": ((0, None), (1, 2)),
}
STARTS = {"subprocess.Popen": (0, 1, 2, 3), "os.exec": (0, 1, None, 2), "os.posix_spawn": (0, 1, None, 2)}
TOOLS = ("orch", "orch-hud", "ask-local", "agentboard", "focus", "ext-agent", "heavy-slot")
OUTSIDE_AI = ("agy", "codex", "cursor-agent", "coderabbit")


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _handle_folder(fd: int) -> str:
    if hasattr(fcntl, "F_GETPATH"):
        return os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0")[0])
    return os.readlink(f"/proc/self/fd/{fd}")


def _check_path(event: str, args: tuple, index: int, handle: "int | None") -> None:
    arg = args[index]
    if not isinstance(arg, (str, bytes, os.PathLike)):
        return
    path = os.fsdecode(arg)
    if not os.path.isabs(path):
        # os.open() does not report its folder handle. shutil.rmtree opens folders that way, to read only.
        if event == "open" and args[1] is None and not args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            return
        try:
            fd = -1 if handle is None else args[handle]
            path = os.path.join(_handle_folder(fd) if fd >= 0 else os.getcwd(), path)
        except OSError:
            return
    folder, name = os.path.split(path)
    for real in (os.path.realpath(path), os.path.join(os.path.realpath(folder), name)):  # the file, and the link
        if any(_inside(real, p) for p in PROTECTED):
            raise RuntimeError(f"test touched the real orchestrator files: {event} {real}")


def _check_start(executable, argv, cwd, env) -> None:
    env = {os.fsdecode(k): os.fsdecode(v) for k, v in (os.environ if env is None else env).items()}
    cwd = os.fsdecode(cwd or os.getcwd())
    argv = [argv] if isinstance(argv, (str, bytes, os.PathLike)) else argv
    words = {w for a in (executable, *argv) if a is not None for w in (os.fsdecode(a), *os.fsdecode(a).split())}
    started = {os.path.realpath(os.path.join(cwd, w)) for w in words if os.path.basename(w) in TOOLS}
    if not started:
        return
    real_tool = any(_inside(path, str(ROOT)) for path in started)
    for var in ("HOME", "ORCH_CONFIG_DIR", "ORCH_STATE_DIR"):
        value = env.get(var)
        if not value:
            if real_tool:
                raise RuntimeError(f"test started a real tool without {var}: {argv}")
            continue
        if value.startswith("~"):
            value = env.get("HOME", "") + value[1:]
        path = os.path.realpath(os.path.join(cwd, value))
        in_home = path == REAL_HOME or (_inside(path, REAL_HOME) and not _inside(path, TEMP))
        if in_home or any(_inside(path, p) for p in PROTECTED):
            raise RuntimeError(f"test started a tool with a real folder in {var}: {argv}")
    names = {os.path.basename(path) for path in started}
    if "heavy-slot" in names and os.path.realpath(env.get("TMPDIR") or "/tmp") in (TEMP, os.path.realpath("/tmp")):
        raise RuntimeError(f"test started heavy-slot on the real slots, without its own TMPDIR: {argv}")
    if "ext-agent" in names or ("orch" in names and "review" in words):
        for name in OUTSIDE_AI:
            found = shutil.which(name, path=env.get("PATH", ""))
            if found and not _inside(os.path.realpath(found), TEMP):
                raise RuntimeError(f"test could reach the real {name}: {argv}")


def _guard(event: str, args: tuple) -> None:
    for index, handle in WATCHED.get(event, ()):
        _check_path(event, args, index, handle)
    if event in STARTS:
        _check_start(*(None if i is None else args[i] for i in STARTS[event]))


# The caller's own settings could lead back to real files, such as a running focus timer.
for _name in [k for k in os.environ if k.startswith(("FOCUS_", "GIT_", "ORCH_", "AGENTBOARD_", "LOCAL_LLM_", "EXT_AGENT_", "AGY_", "HEAVY_"))]:
    del os.environ[_name]
_session = tempfile.TemporaryDirectory(prefix="orch-tests-")
os.environ.update(
    HOME=f"{_session.name}/home",
    ORCH_CONFIG_DIR=f"{_session.name}/config",
    ORCH_STATE_DIR=f"{_session.name}/state",
)
os.mkdir(os.environ["HOME"])
# In a background job SIGINT is ignored, and every tool a test starts would inherit that.
signal.signal(signal.SIGINT, signal.default_int_handler)
sys.addaudithook(_guard)


@pytest.fixture(autouse=True)
def _isolated_orchestrator(tmp_path_factory, monkeypatch):
    base = tmp_path_factory.mktemp("isolated")
    (base / "home").mkdir()
    monkeypatch.setenv("HOME", str(base / "home"))
    monkeypatch.setenv("ORCH_CONFIG_DIR", str(base / "config"))
    monkeypatch.setenv("ORCH_STATE_DIR", str(base / "state"))
