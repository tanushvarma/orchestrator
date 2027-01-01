"""May this repo be sent to an outside AI tool? The one place that decides (ADR 0018, decision 3).

`orch review` asks about a task, `ext-agent` about a folder. Both need an explicit
`"external_agents": true` in repos.json. Anything missing, unknown or unreadable is a no, and nothing
overrides a no.

ext-agent is a shell script, so this file is also a command:

    python3 -I external_agents.py FOLDER [FIRST_LIST]

It exits 0 and prints three NUL-terminated fields: the repo list used, the top folder of the repo
(empty if FOLDER is in no git repo) and FOLDER's path below it. A refusal exits 2 with one line on
stderr that starts with REFUSAL_PREFIX.

Standard library only, Python 3.10+.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import orch_paths  # noqa: E402

# How orch tells an ext-agent refusal from a usage error: both exit 2.
REFUSAL_PREFIX = "ext-agent: refused: "


class Refused(Exception):
    """The repo may not be sent out. The message is one line, without a final full stop."""

    def __init__(self, reason: str) -> None:
        super().__init__(re.sub(r"[\x00-\x1f\x7f]+", " ", reason))


class FolderAnswer(NamedTuple):
    repos_file: str  # real path of the repo list that gave the answer
    top: str  # top folder of the repo or worktree; empty outside git
    prefix: str  # the folder's path below `top`, with a final slash; empty at the top


def task_refusal(alias: object, worktree: Path, first_list: str) -> str | None:
    """Why this task's repo may not go to an outside AI, or None if it may.

    `first_list` is the real path of the repo list this run started with: a different one is a no.
    """
    try:
        _check_task(alias, worktree, first_list)
    except Refused as exc:
        return str(exc)
    return None


def _check_task(alias: object, worktree: Path, first_list: str) -> None:
    repos_file, repos = _load_repos(first_list)
    if not isinstance(alias, str) or alias not in repos:
        raise Refused(f"the alias is not registered in {repos_file}")
    _require_yes(alias, repos[alias], repos_file)
    # The alias may have been reassigned since the task was spawned: check the worktree itself.
    repo_path = Path(repos[alias]["path"])
    if not _is_git_root(repo_path):
        raise Refused("the path registered under this alias is not the root of a git repo")
    if not _is_git_root(worktree) or not _is_worktree_of(repo_path, worktree):
        raise Refused("the task's worktree does not belong to the repo registered under this alias")
    _require_yes_from_every_alias(repos, worktree, repos_file)


def check_folder(folder: Path, first_list: str | None = None) -> FolderAnswer:
    """Raise Refused unless `folder` is in a repo that may go to an outside AI, or in no git repo at all."""
    repos_file, repos = _load_repos(first_list)
    real_list = os.path.realpath(repos_file)
    if not folder.is_dir():
        raise Refused(f"{folder} is not a folder")
    top = _git(folder, "rev-parse", "--show-toplevel")
    if not top:
        # Not the same as "no repo": git also fails on a damaged repo, or inside a .git folder.
        if _git(folder, "rev-parse", "--git-dir") is not None or _has_git_above(folder):
            raise Refused(f"cannot tell which repo {folder} belongs to")
        return FolderAnswer(real_list, "", "")
    root = Path(top)
    # core.worktree can make git name a folder that has nothing to do with this one.
    if not any(_same_dir(root, parent) for parent in _with_parents(folder)):
        raise Refused(f"cannot tell which repo {folder} belongs to")
    registered = any(
        _is_git_root(Path(entry["path"])) and _is_worktree_of(Path(entry["path"]), root) for entry in repos.values()
    )
    if not registered:
        raise Refused(f"the git repo {top} is not registered in {repos_file}")
    _require_yes_from_every_alias(repos, root, repos_file)
    return FolderAnswer(real_list, top, _git(folder, "rev-parse", "--show-prefix") or "")


def _load_repos(first_list: str | None) -> tuple[Path, dict[str, dict]]:
    """The repo list and its entries, with ~ expanded. One malformed entry makes the whole list invalid."""
    try:
        repos_file = orch_paths.config_dir() / "repos.json"
    except orch_paths.PathError as exc:
        raise Refused(str(exc)) from exc
    if first_list and os.path.realpath(repos_file) != first_list:
        raise Refused(f"the repo list is now {repos_file}, not {first_list} as at the start")
    try:
        cfg = json.loads(
            repos_file.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_keys,
            parse_constant=_reject_constant,
        )
    except OSError as exc:
        raise Refused(f"cannot read {repos_file} ({exc.strerror or type(exc).__name__})") from exc
    except (ValueError, RecursionError) as exc:  # ValueError covers bad JSON and bad UTF-8
        raise Refused(f"{repos_file} is not valid JSON ({exc})") from exc
    repos = cfg.get("repos") if isinstance(cfg, dict) else None
    if not isinstance(repos, dict):
        raise Refused(f'{repos_file} has no valid "repos" object')

    # One bad entry makes the whole list untrustworthy: it may be a second alias of this repo.
    for name, entry in repos.items():
        path = entry.get("path") if isinstance(entry, dict) else None
        if not isinstance(path, str) or not path.strip():
            raise Refused(f"alias '{name}' has no valid entry with a path in {repos_file}")
        if "external_agents" in entry and not isinstance(entry["external_agents"], bool):
            raise Refused(
                f"external_agents must be true or false for alias '{name}' in {repos_file}, "
                f"not {json.dumps(entry['external_agents'])}"
            )
    try:
        orch_paths.expand_repo_paths(cfg)
    except orch_paths.PathError as exc:
        raise Refused(str(exc)) from exc
    return repos_file, repos


def _require_yes(alias: str, entry: dict, repos_file: Path) -> None:
    answer = entry.get("external_agents")
    if answer is None:
        raise Refused(
            f"alias '{alias}' has no answer in {repos_file}: add \"external_agents\": true to its entry "
            'to allow outside AI tools, or "external_agents": false to keep them out'
        )
    if answer is not True:
        raise Refused(f"external_agents is false for alias '{alias}' in {repos_file}")


def _require_yes_from_every_alias(repos: dict[str, dict], worktree: Path, repos_file: Path) -> None:
    """The same repo may be registered twice. A no wins, and so does a missing answer: it is not a yes."""
    common = _git_common_dir(worktree)
    for alias, entry in repos.items():
        if entry.get("external_agents") is not True and _same_dir(common, _git_common_dir(Path(entry["path"]))):
            _require_yes(alias, entry, repos_file)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    obj: dict = {}
    for key, value in pairs:
        if key in obj:  # json would silently keep the last one, so a later "true" could hide a "false"
            raise ValueError(f"duplicate key {json.dumps(key)}")
        obj[key] = value
    return obj


def _reject_constant(name: str) -> None:
    raise ValueError(f"{name} is not a JSON value")


def _git(path: Path, *args: str) -> str | None:
    """Output of a git command run in `path`, or None if it fails or `path` is missing or unusable."""
    # No GIT_* variable may choose which repo git looks at, or where it stops looking.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        res = subprocess.run(["git", *args], cwd=path, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    except (OSError, ValueError):
        return None
    return res.stdout.rstrip("\n") if res.returncode == 0 else None


def _git_common_dir(path: Path) -> Path | None:
    """Real path of the git dir shared by a repo and all its worktrees; None if `path` is not in a repo."""
    out = _git(path, "rev-parse", "--git-common-dir")
    return None if out is None else Path(os.path.realpath(path / out))


def _same_dir(a: Path | None, b: Path | None) -> bool:
    try:
        # samefile rather than ==: macOS paths may differ only in letter case.
        return a is not None and b is not None and os.path.samefile(a, b)
    except OSError:
        return False


def _with_parents(folder: Path) -> tuple[Path, ...]:
    real = Path(os.path.realpath(folder))
    return (real, *real.parents)


def _has_git_above(folder: Path) -> bool:
    return any(os.path.lexists(parent / ".git") for parent in _with_parents(folder))


def _is_git_root(path: Path) -> bool:
    """True only for the top folder of a repo or worktree: git also answers from any subfolder."""
    top = _git(path, "rev-parse", "--show-toplevel")
    return bool(top) and _same_dir(path, Path(top))


def _is_worktree_of(repo_path: Path, worktree: Path) -> bool:
    """True if both share one git dir and the repo lists `worktree`: a copied .git file is not enough."""
    if not _same_dir(_git_common_dir(worktree), _git_common_dir(repo_path)):
        return False
    listing = _git(repo_path, "worktree", "list", "--porcelain") or ""
    prefix = "worktree "
    return any(_same_dir(worktree, Path(line[len(prefix):])) for line in listing.split("\n") if line.startswith(prefix))


def main(argv: list[str]) -> int:
    try:
        answer = check_folder(Path(argv[0]), argv[1] if len(argv) > 1 else None)
    except Refused as exc:
        reason = str(exc)
    except Exception as exc:  # a check that did not finish is not a yes
        reason = str(Refused(f"the permission check failed ({type(exc).__name__}: {exc})"))
    else:
        sys.stdout.buffer.write(b"".join(os.fsencode(field) + b"\0" for field in answer))
        return 0
    print(f"{REFUSAL_PREFIX}{reason}. Use a Claude subagent instead.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
