"""Where the orchestrator's config and state live: the one place that decides (ADR 0018, decision 2).

Config is repos.json plus an optional local-models.json. State is the ledger, logs, handoffs and
everything else the tools write. Each is either in its new folder under the home directory or in its
old place in the repo's main checkout, never in both: two tools on different ledgers would lose work.
So anything unclear is a PathError, not a fallback.

Lookups create nothing. Standard library only, Python 3.10+, no side effects on import.
"""

import functools
import os
import stat
from pathlib import Path

CHECKOUT = Path(__file__).resolve().parent.parent  # may be a linked worktree

# Stands in for a folder that could not be decided: nothing can be read or written below it.
UNRESOLVED = Path(os.devnull)


class PathError(Exception):
    """The location is ambiguous or unusable. The message is one line, meant for the user."""


def _only_path_errors(lookup):
    """Whatever goes wrong in a lookup (a file vanishing halfway, say) is a PathError, so a tool can still start."""

    @functools.wraps(lookup)
    def wrapper(*args):
        try:
            return lookup(*args)
        except PathError:
            raise
        except Exception as exc:
            raise PathError(f"Cannot work out where config and state are: {' '.join(str(exc).split())}") from exc

    return wrapper


@_only_path_errors
def config_dir() -> Path:
    """The folder that holds repos.json."""
    override = _override("ORCH_CONFIG_DIR")
    if override:
        _is_file(override / "repos.json", "ORCH_CONFIG_DIR")
        return override
    new, old = _new_config_dir(), _main_checkout("ORCH_CONFIG_DIR")
    return _the_one_with("repos.json", new, old, "ORCH_CONFIG_DIR") or new


@_only_path_errors
def state_dir() -> Path:
    """The real folder that holds ledger.json, logs/, handoffs/ and local/. It may not exist yet.

    Links are followed here, once: the lock, the logs and the ledger must share one folder whichever
    way a tool got to it.
    """
    var = "ORCH_STATE_DIR"
    folder = _override(var)
    if not folder:
        new = _home() / ".local" / "state" / "orchestrator"
        old = _main_checkout(var) / "state"
        folder = _the_one_with("ledger.json", new, old, var)
        if not folder:
            folder = old if not _is_folder(new, var) and _is_folder(old, var) else new
    ledger = folder / "ledger.json"
    if not _is_file(ledger, var):
        return Path(os.path.realpath(folder))
    real = Path(os.path.realpath(ledger))
    if real.name != "ledger.json":
        raise PathError(f"{ledger} links to {real}, which is not called ledger.json: fix it, or set {var} to the folder to use")
    return real.parent


@_only_path_errors
def local_models_file() -> Path:
    """The user's local-models.json if there is one, else the list shipped with this checkout.

    The old config place is not searched: the file there is the main checkout's shipped list.
    """
    own = (_override("ORCH_CONFIG_DIR") or _new_config_dir()) / "local-models.json"
    return own if _is_file(own, "ORCH_CONFIG_DIR") else CHECKOUT / "local-models.json"


@_only_path_errors
def missing_repos_message(repos_file: Path) -> str:
    text = f"Missing {repos_file}: copy {CHECKOUT / 'repos.example.json'} there and edit it"
    if not _override("ORCH_CONFIG_DIR"):
        text += f" (the old place, {_main_checkout('ORCH_CONFIG_DIR') / 'repos.json'}, still works too)"
    return text


def expand_user(path: str) -> str:
    """Expand a leading ~. With HOME="" Python would turn ~/x into /x, so that is an error."""
    home = os.environ.get("HOME")
    if (path == "~" or path.startswith("~/")) and home is not None and not os.path.isabs(home):
        raise PathError(f"Cannot expand {path}: HOME is {home!r}, set it to your home folder")
    return os.path.expanduser(path)


def expand_repo_paths(cfg: object) -> None:
    """Expand ~ in the path of every repo in a loaded repos.json, in place. Checks only that HOME is usable."""
    repos = cfg.get("repos") if isinstance(cfg, dict) else None
    for entry in repos.values() if isinstance(repos, dict) else ():
        if isinstance(entry, dict) and isinstance(entry.get("path"), str):
            entry["path"] = expand_user(entry["path"])


def make_private_dir(folder: Path) -> None:
    """Like mkdir -p, but every folder it has to create is readable by the user only."""
    if ".." in folder.parts:
        folder = Path(os.path.realpath(folder))  # a/../b must not create a
    for path in (*reversed(folder.parents), folder):
        if not path.is_dir():
            path.mkdir(mode=0o700, exist_ok=True)


def folder_problem(exc: OSError, folder: Path) -> str | None:
    """One line for the user if `exc` is about `folder`, something in it or a folder above it; else None."""
    if not isinstance(exc.filename, (str, bytes, os.PathLike)):
        return None
    path = Path(os.fsdecode(exc.filename))
    if path != folder and folder not in path.parents and path not in folder.parents:
        return None
    return f"Cannot use the state folder {folder}: {exc.strerror or type(exc).__name__} ({path})"


def _override(var: str) -> Path | None:
    value = os.environ.get(var)
    if not value:
        return None
    path = Path(expand_user(value))
    if not path.is_absolute():
        raise PathError(f"{var} must be a full path or start with ~/, not {value!r}")
    if ".." in path.parts:
        _mode(path, var)  # a broken link is an error before it is resolved away
        path = Path(os.path.realpath(path))
    return path


def _home() -> Path:
    home = Path(expand_user("~"))
    if not home.is_absolute():
        raise PathError("Cannot find your home folder: set HOME, or both ORCH_CONFIG_DIR and ORCH_STATE_DIR")
    return home


def _new_config_dir() -> Path:
    return _home() / ".config" / "orchestrator"


def _the_one_with(name: str, new: Path, old: Path, var: str) -> Path | None:
    """Whichever folder has `name`; None if neither does. Two separate files are an error."""
    in_new, in_old = _is_file(new / name, var), _is_file(old / name, var)
    if in_new and in_old and not _same_file(new / name, old / name):
        # Even with the same contents: the first write would make them differ.
        raise PathError(f"Found two separate files, {new / name} and {old / name}: set {var} to the folder to use")
    return new if in_new else old if in_old else None


def _same_file(a: Path, b: Path) -> bool:
    """True if links lead to one name in one folder. Hard links are two names: the first write parts them."""
    a, b = Path(os.path.realpath(a)), Path(os.path.realpath(b))
    return a.name == b.name and os.path.samefile(a.parent, b.parent)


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
    mode = _mode(CHECKOUT / ".git", var)
    if mode is None or stat.S_ISDIR(mode):
        return CHECKOUT
    try:
        common = _common_git_dir(CHECKOUT / ".git")
        if common is None:
            return CHECKOUT
        # A bare repo has no checkout at all, even if its folder is called .git.
        if common.name != ".git" or not (common.parent / "bin" / "orch").is_file():
            raise ValueError(f"there is none next to {common}")
    except (OSError, ValueError) as exc:
        reason = f"{exc.filename}: {exc.strerror}" if isinstance(exc, OSError) else exc
        raise PathError(f"Cannot find the main checkout of the worktree {CHECKOUT} ({reason}): "
                        f"set {var} to the folder to use") from exc
    return common.parent


def _common_git_dir(dot_git: Path) -> Path | None:
    """The git dir a linked worktree shares with its main checkout; None if this is not a linked worktree.

    `dot_git` is a .git that is not a folder. Damaged data raises OSError or ValueError.
    """
    if not dot_git.is_file():
        raise ValueError(f"{dot_git} is neither a file nor a folder")
    line = _read_line(dot_git)
    target = line.removeprefix("gitdir:").strip()
    if not line.startswith("gitdir:") or not target:
        raise ValueError(f"{dot_git} does not name a git dir")
    git_dir = dot_git.parent / target
    _require_folder(git_dir)
    pointer = git_dir / "commondir"
    try:
        pointer.lstat()
    except FileNotFoundError:
        # Normal for a submodule or a separate git dir, but not for a linked worktree's git dir.
        above = git_dir.parent.parent
        in_worktrees = git_dir.parent.name == "worktrees" and (above.name == ".git" or (above / "HEAD").exists())
        if in_worktrees or os.path.lexists(git_dir / "gitdir"):
            raise ValueError(f"{pointer} is missing") from None
        return None
    target = _read_line(pointer).strip()
    if not target:
        raise ValueError(f"{pointer} is empty")
    common = Path(os.path.realpath(git_dir / target))
    _require_folder(common)
    return common


def _require_folder(path: Path) -> None:
    if not stat.S_ISDIR(path.stat().st_mode):
        raise ValueError(f"{path} is not a folder")


def _read_line(path: Path) -> str:
    return os.fsdecode(path.read_bytes()).rstrip("\r\n")
