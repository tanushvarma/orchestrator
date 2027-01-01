"""Where the orchestrator's config and state live: the one place that decides (ADR 0018, decision 2).

Config is repos.json plus an optional local-models.json. State is the ledger, logs, handoffs and
everything else the tools write. Each is either in its new folder under the home directory or in its
old place in the repo's main checkout, never in both: two tools on different ledgers would lose work.
So anything unclear is a PathError, not a fallback.

Lookups create nothing. Standard library only, Python 3.10+, no side effects on import.
"""

import os
import stat
from pathlib import Path

CHECKOUT = Path(__file__).resolve().parent.parent  # may be a linked worktree

# Stands in for a folder that could not be decided: nothing can be read or written below it.
UNRESOLVED = Path(os.devnull)


class PathError(Exception):
    """The location is ambiguous or unusable. The message is one line, meant for the user."""


def config_dir() -> Path:
    """The folder that holds repos.json."""
    override = _override("ORCH_CONFIG_DIR")
    if override:
        _is_file(override / "repos.json", "ORCH_CONFIG_DIR")
        return override
    new, old = _new_config_dir(), _main_checkout("ORCH_CONFIG_DIR")
    return _the_one_with("repos.json", new, old, "ORCH_CONFIG_DIR") or new


def state_dir() -> Path:
    """The folder that holds ledger.json, logs/, handoffs/ and local/. It may not exist yet."""
    override = _override("ORCH_STATE_DIR")
    if override:
        _is_file(override / "ledger.json", "ORCH_STATE_DIR")
        return override
    new = _home("ORCH_STATE_DIR") / ".local" / "state" / "orchestrator"
    old = _main_checkout("ORCH_STATE_DIR") / "state"
    found = _the_one_with("ledger.json", new, old, "ORCH_STATE_DIR")
    if found:
        return found
    return old if not _is_folder(new, "ORCH_STATE_DIR") and _is_folder(old, "ORCH_STATE_DIR") else new


def local_models_file() -> Path:
    """The user's local-models.json if there is one, else the list shipped with this checkout.

    The old config place is not searched: the file there is the main checkout's shipped list.
    """
    own = (_override("ORCH_CONFIG_DIR") or _new_config_dir()) / "local-models.json"
    return own if _is_file(own, "ORCH_CONFIG_DIR") else CHECKOUT / "local-models.json"


def missing_repos_message(repos_file: Path) -> str:
    text = f"Missing {repos_file}: copy {CHECKOUT / 'repos.example.json'} there and edit it"
    if not _override("ORCH_CONFIG_DIR"):
        text += f" (the old place, {_main_checkout('ORCH_CONFIG_DIR') / 'repos.json'}, still works too)"
    return text


def expand_repo_paths(cfg: object) -> None:
    """Expand ~ in the path of every repo in a loaded repos.json, in place. Checks nothing."""
    repos = cfg.get("repos") if isinstance(cfg, dict) else None
    for entry in repos.values() if isinstance(repos, dict) else ():
        if isinstance(entry, dict) and isinstance(entry.get("path"), str):
            entry["path"] = os.path.expanduser(entry["path"])


def make_private_dir(folder: Path) -> None:
    """Like mkdir -p, but every folder it has to create is readable by the user only."""
    for path in (*reversed(folder.parents), folder):
        if not path.is_dir():
            path.mkdir(mode=0o700, exist_ok=True)


def _override(var: str) -> Path | None:
    value = os.environ.get(var)
    if not value:
        return None
    path = Path(os.path.expanduser(value))
    if not path.is_absolute():
        raise PathError(f"{var} must be a full path or start with ~/, not {value!r}")
    return path


def _home(var: str) -> Path:
    home = Path(os.path.expanduser("~"))
    if not home.is_absolute():
        raise PathError(f"Cannot find your home folder: fix HOME, or set {var} to the folder to use")
    return home


def _new_config_dir() -> Path:
    return _home("ORCH_CONFIG_DIR") / ".config" / "orchestrator"


def _the_one_with(name: str, new: Path, old: Path, var: str) -> Path | None:
    """Whichever folder has `name`; None if neither does. Two separate files are an error."""
    in_new, in_old = _is_file(new / name, var), _is_file(old / name, var)
    if in_new and in_old and not os.path.samefile(new / name, old / name):
        # Even with the same contents: the first write would make them differ.
        raise PathError(f"Found two separate files, {new / name} and {old / name}: set {var} to the folder to use")
    return new if in_new else old if in_old else None


def _is_file(path: Path, var: str) -> bool:
    """True for a readable file, False if nothing is there. Anything else is an error."""
    mode = _mode(path, var)
    if mode is None:
        return False
    if not stat.S_ISREG(mode):
        raise PathError(f"{path} is not a file: fix it, or set {var} to the folder to use")
    try:
        path.open("rb").close()
    except OSError as exc:
        raise _unusable(path, exc, var) from exc
    return True


def _is_folder(path: Path, var: str) -> bool:
    mode = _mode(path, var)
    if mode is not None and not stat.S_ISDIR(mode):
        raise PathError(f"{path} is not a folder: fix it, or set {var} to the folder to use")
    return mode is not None


def _mode(path: Path, var: str) -> int | None:
    """File mode of `path`, or None if it does not exist."""
    try:
        return path.stat().st_mode
    except FileNotFoundError:
        # A broken link here or further up (an unmounted disk, say) is not the same as "no file".
        for part in (path, *path.parents):
            if os.path.lexists(part):
                if part.is_symlink() and not part.exists():
                    raise PathError(f"{part} is a broken link: fix it, or set {var} to the folder to use") from None
                break
        return None
    except OSError as exc:
        raise _unusable(path, exc, var) from exc


def _unusable(path: Path, exc: OSError, var: str) -> PathError:
    return PathError(f"Cannot read {path} ({exc.strerror or type(exc).__name__}): fix it, or set {var} to the folder to use")


def _main_checkout(var: str) -> Path:
    """The repo's main checkout, which differs from CHECKOUT in a linked git worktree.

    Reads git's own files rather than running git: GIT_DIR and the like cannot redirect it, a folder
    without .git works, and a repo further up the tree is not mistaken for this one.
    """
    dot_git = CHECKOUT / ".git"
    mode = _mode(dot_git, var)
    if mode is None or stat.S_ISDIR(mode):
        return CHECKOUT
    try:
        git_dir = CHECKOUT / _read_line(dot_git).removeprefix("gitdir:").strip()
        git_dir.stat()
        try:
            common = Path(os.path.realpath(git_dir / _read_line(git_dir / "commondir")))
        except FileNotFoundError:
            return CHECKOUT  # a submodule or a separate git dir, not a linked worktree
        common.stat()
    except OSError as exc:
        raise PathError(f"Cannot find the main checkout of the worktree {CHECKOUT} "
                        f"({exc.strerror or type(exc).__name__}): set {var} to the folder to use") from exc
    if common.name != ".git":
        raise PathError(f"The worktree {CHECKOUT} has no main checkout next to {common}: set {var} to the folder to use")
    return common.parent


def _read_line(path: Path) -> str:
    return os.fsdecode(path.read_bytes()).rstrip("\r\n")
