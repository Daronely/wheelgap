"""The checker link that reruns exactly this check (`--share`, the Action's share line, and the
MCP's share_url).

The link must rerun exactly the check that produced it, or not be there at all. So it is built from
wheelgap's own report of the run (the targets it resolved from aliases, groups, `next`,
`[tool.wheelgap]`, `.python-version` or the run's Python, and the file it read), in the query the
checker page's `toQuery` builds (wheelgap/tracker site/check/check-logic.mjs), and only when the
page can check the same thing:

- a public repository on github.com (`--share` reads `OWNER/NAME` from the input's git remote and
  confirms with one unauthenticated `api.github.com/repos/OWNER/NAME` request through
  `pypi.fetch_json`, which already handles https and timeouts; the Action passes `github.*` values
  through env instead, as before);
- args with at most one input and only -p/--python, -t/--target, --explain and -q/--quiet/--no-quiet,
  so no --dist, --dockerfile, `diff`, --glibc, --ignore, --extra or any other flag the page has no
  setting for;
- no [tool.wheelgap] setting other than python, targets and quiet beside the input;
- one file read, in a checkout of this same repository (its origin remote), which goes in `lock=`;
- every Python and platform one the page's queryTargets keeps, and the targets every Python on
  every platform.

The rules below are the ones scripts/action_share_link.py applied for the Action (#991); this module
is the package copy the CLI's `--share` (#995) and the MCP's share_url (#996) build links with, and
the script now re-exports them so the Action's behavior is unchanged.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

try:  # scripts/action_share_link.py loads this file without the package on the runner's Python 3.9
    from . import pypi
except ImportError:  # pragma: no cover - the action script's standalone mode
    pypi = None  # type: ignore[assignment]

CHECK_URL = "https://wheelgap.github.io/tracker/check/"
SERVER = "https://github.com"
API = "https://api.github.com/repos/"
# check-logic.mjs PLATFORMS, and queryTargets' rule for a Python (PYTHONS are all 3.1x).
CHECKER_PLATFORMS = (
    "linux-x86_64",
    "linux-aarch64",
    "musl-x86_64",
    "musl-aarch64",
    "macos-arm64",
    "macos-x86_64",
    "win-amd64",
    "win-arm64",
)
CHECKER_PYTHON = re.compile(r"3\.1[0-9]t?")
VALUE_FLAGS = ("-p", "--python", "-t", "--target")
PLAIN_FLAGS = ("--explain", "-q", "--quiet", "--no-quiet")
CONFIG_KEYS = ("python", "targets", "quiet")
REPO = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")
# A github.com `origin` URL, with or without a scheme, and with or without credentials in it
# (https://x-access-token:…@github.com/OWNER/NAME.git, as CI checkouts have).
REMOTE = re.compile(
    r"(?:https?://|git://|ssh://)?(?:[^\s@/]+@)?(?:www\.)?github\.com[:/]([A-Za-z0-9-]+)/([A-Za-z0-9._-]+?)(?:\.git)?/?$"
)
# The Action passes what github.* told it through these; the CLI resolves the remote itself.
ENV_KEYS = dict(WHEELGAP_SHARE="true", WHEELGAP_REPO_PRIVATE="false", WHEELGAP_SERVER_URL=SERVER)


def the_input(argv: list[str]) -> str | None:
    """The one input the args name ("." when none), or None when they hold anything the page can't repeat."""
    inputs: list[str] = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg in VALUE_FLAGS:
            if index + 1 >= len(argv):
                return None
            index += 2
            continue
        if arg.startswith(("--python=", "--target=")) or (arg[:2] in ("-p", "-t") and len(arg) > 2):
            index += 1
            continue
        if arg in PLAIN_FLAGS:
            index += 1
            continue
        if arg.startswith("-"):  # every other flag, and `--`
            return None
        inputs.append(arg)
        index += 1
    if len(inputs) > 1 or inputs == ["diff"]:
        return None
    return inputs[0] if inputs else "."


def config_ok(item: str) -> bool:
    """No [tool.wheelgap] setting the page has no equivalent for, in the pyproject.toml wheelgap reads for item."""
    path = Path(item)
    folder = path if path.is_dir() else path.parent
    try:
        text = (folder / "pyproject.toml").read_text(encoding="utf-8")
    except FileNotFoundError:
        return True
    except (OSError, UnicodeDecodeError):
        return False
    if "wheelgap" not in text:
        return True
    try:
        import tomllib
    except ImportError:  # Python before 3.11: the table can't be read, so it can't be vouched for
        return False
    try:
        table = tomllib.loads(text).get("tool", {}).get("wheelgap", {})
    except tomllib.TOMLDecodeError:
        return False
    return isinstance(table, dict) and all(key in CONFIG_KEYS for key in table)


def checked_file(item: str, report: dict[str, Any]) -> Path | None:
    """The one file the run read: the input itself, or the one file `wheelgap DIR` picked in it."""
    if len(report.get("sources") or []) != 1:
        return None
    path = Path(item)
    if path.is_file():
        return path
    found = report.get("directory_inputs") or []
    if not path.is_dir() or len(found) != 1 or Path(found[0]["directory"]).resolve() != path.resolve():
        return None
    return path / found[0]["file"]


def git(folder: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=False)
    except OSError:
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def repo_path(file: Path, repo: str) -> str | None:
    """file's path in the repository, when it is in a checkout of `repo` (not another repository checked out)."""
    root = git(file.resolve().parent, "rev-parse", "--show-toplevel")
    remote = git(file.resolve().parent, "config", "--get", "remote.origin.url")
    if not root or not remote:
        return None
    found = REMOTE.fullmatch(remote)
    if not found or f"{found.group(1)}/{found.group(2)}".lower() != repo.lower():
        return None
    try:
        path = file.resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return None
    # fromQuery's rule for lock=.
    if len(path) >= 300 or any(part in ("", ".", "..") for part in path.split("/")):
        return None
    return path


def targets(report: dict[str, Any]) -> tuple[list[str], list[str]] | None:
    """The Pythons and platforms, when the page keeps them all and the run checked each Python on each platform."""
    if report.get("ignored") or report.get("ignored_targets") or report.get("advisory"):
        return None
    pairs = [(t.get("python"), t.get("platform")) for t in report.get("targets") or []]
    pythons = list(dict.fromkeys(p for p, _ in pairs))
    platforms = list(dict.fromkeys(t for _, t in pairs))
    if not pairs or not all(isinstance(p, str) and CHECKER_PYTHON.fullmatch(p) for p in pythons):
        return None
    if not all(t in CHECKER_PLATFORMS for t in platforms):
        return None
    if len(pairs) != len(set(pairs)) or set(pairs) != {(p, t) for p in pythons for t in platforms}:
        return None
    return pythons, platforms


def _form(value: str) -> str:
    """URLSearchParams' encoding (application/x-www-form-urlencoded)."""
    out = []
    for byte in value.encode("utf-8"):
        char = chr(byte)
        if char.isascii() and (char.isalnum() or char in "*-._"):
            out.append(char)
        elif char == " ":
            out.append("+")
        else:
            out.append(f"%{byte:02X}")
    return "".join(out)


def to_query(repo: str, lock: str, pythons: list[str], platforms: list[str]) -> str:
    """check-logic.mjs toQuery for {repo, lockfile, pythons, platforms}."""
    pairs = [("repo", repo), ("lock", lock), ("py", ",".join(pythons)), ("t", ",".join(platforms))]
    query = "&".join(f"{key}={_form(value)}" for key, value in pairs)
    return query.replace("%2F", "/").replace("%2C", ",")


def public_repo(folder: Path) -> tuple[str, str] | None:
    """OWNER/NAME of the folder's github.com `origin` remote, when the repository is public.

    One unauthenticated api.github.com request, through `pypi.fetch_json` (https, retries, timeouts).
    Never with --offline: the caller decides that; this function only looks.
    """
    if pypi is None:  # pragma: no cover - the action script never calls this
        return None
    remote = git(folder, "config", "--get", "remote.origin.url")
    if not remote:
        return None
    found = REMOTE.fullmatch(remote)
    if not found:
        return None
    owner, name = found.group(1), found.group(2)
    try:
        answer = pypi.fetch_json(f"{API}{owner}/{name}", timeout=5.0, attempts=1)
    except Exception:  # a private repo (404), no network, a timeout: no link, never an error
        return None
    if answer.get("private") is True or answer.get("full_name", "").lower() != f"{owner}/{name}".lower():
        return None
    return owner, name


def enabled(environ: dict[str, str]) -> bool:
    """A public github.com repository with share on (the Action's step passes `github.*` values through env)."""
    return (
        environ.get("WHEELGAP_SHARE", "") == "true"
        and environ.get("WHEELGAP_REPO_PRIVATE", "") == "false"
        and environ.get("WHEELGAP_SERVER_URL", "") == SERVER
        and REPO.fullmatch(environ.get("WHEELGAP_REPO", "")) is not None
        and not environ.get("WHEELGAP_DIST", "")
    )


def allowed(argv: list[str], environ: dict[str, str]) -> bool:
    item = the_input(argv)
    return enabled(environ) and item is not None and config_ok(item)


def share_url(report: dict[str, Any], *, repo: str, item: str, environ: dict[str, str] | None = None) -> str | None:
    """The checker URL for this run's report in `repo`, or None when the page can't rerun exactly this check.

    `item` is the input the args name (the_input); for the Action's env-driven form, environ carries
    WHEELGAP_REPO as before (scripts/action_share_link.py), while the CLI passes the repo it resolved
    from the git remote and confirmed public.
    """
    if environ is not None and environ.get("WHEELGAP_REPO") != repo:
        return None
    file = checked_file(item, report)
    found = targets(report)
    if file is None or found is None:
        return None
    lock = repo_path(file, repo)
    if lock is None:
        return None
    return f"{CHECK_URL}?{to_query(repo, lock, *found)}"
