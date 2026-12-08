"""`--share` (#995): the checker link after the text report, only when the checker page can repeat
exactly this check — a public github.com repository the input is checked out from, the flags the page
has settings for, and targets the page keeps. The rules live in `wheelgap.share`; the Action's share
line (#991) and the MCP's share_url (#996) build links with the same functions.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from wheelgap.cli import main

ROOT = Path(__file__).resolve().parent.parent
CHECKER = "https://wheelgap.github.io/tracker/check/"
PLATFORMS = "linux-x86_64,linux-aarch64,musl-x86_64,musl-aarch64,macos-arm64,macos-x86_64,win-amd64,win-arm64"


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def public_checkout(tmp_path, monkeypatch, fake_pypi):
    """The uvproj fixture in a git checkout of a public github.com repository, with the API faked.

    Wraps the fake_pypi fetch_json (so the index keeps working) and answers the one
    api.github.com/repos/Owner/Name request. Returns (work, urls) — the checkout folder and the
    list of URLs the GitHub API was asked for.
    """
    work = tmp_path / "work"
    shutil.copytree(ROOT / "tests" / "fixtures" / "uvproj", work)
    git(work, "init", "-q")
    git(work, "remote", "add", "origin", "https://github.com/Owner/Name.git")

    from wheelgap import pypi

    urls: list[str] = []
    real = pypi.fetch_json

    def fetch_json(url, *args, **kwargs):
        if url == "https://api.github.com/repos/Owner/Name":
            urls.append(url)
            return {"full_name": "Owner/Name", "private": False}
        return real(url, *args, **kwargs)

    monkeypatch.setattr(pypi, "fetch_json", fetch_json)
    monkeypatch.chdir(work)
    return work, urls


def test_share_prints_the_checker_link(public_checkout, capsys, fake_pypi):
    work, urls = public_checkout
    assert main(["--share", "--exit-zero", "-p", "3.13", "-t", "all"]) == 0
    out = capsys.readouterr().out
    assert f"Share this check: {CHECKER}?repo=Owner/Name&lock=uv.lock&py=3.13&t={PLATFORMS}" in out
    assert urls == ["https://api.github.com/repos/Owner/Name"]  # one unauthenticated request, nothing else


def test_share_needs_the_repo_public(fake_pypi, tmp_path, monkeypatch, capsys, public_checkout):
    work, _ = public_checkout
    from wheelgap import pypi

    def private(url, *args, **kwargs):
        if url.startswith("https://api.github.com/"):
            return {"full_name": "Owner/Name", "private": True}
        return pypi.fetch_json(url, *args, **kwargs)

    monkeypatch.setattr(pypi, "fetch_json", private)
    assert main(["--share", "--exit-zero", "-p", "3.13", "-t", "all"]) == 0
    out = capsys.readouterr().out
    assert "Share this check:" not in out
    assert "no share link: the github.com repository is private" in out


def test_share_reads_a_remote_with_credentials_in_it(public_checkout, capsys, monkeypatch):
    # CI checkouts put a token in the origin URL (https://x-access-token:…@github.com/…): the link
    # still resolves, and the token never appears in it.
    work, _ = public_checkout
    git(work, "remote", "set-url", "origin", "https://x-access-token:s3cret@github.com/Owner/Name.git")
    assert main(["--share", "--exit-zero", "-p", "3.13", "-t", "all"]) == 0
    out = capsys.readouterr().out
    assert f"Share this check: {CHECKER}?repo=Owner/Name&lock=uv.lock&py=3.13&t={PLATFORMS}" in out
    assert "s3cret" not in out


def test_share_needs_a_github_remote(fake_pypi, tmp_path, monkeypatch, capsys):
    work = tmp_path / "work"
    shutil.copytree(ROOT / "tests" / "fixtures" / "uvproj", work)
    git(work, "init", "-q")
    git(work, "remote", "add", "origin", "https://gitlab.com/Owner/Name.git")
    monkeypatch.chdir(work)
    assert main(["--share", "--exit-zero", "-p", "3.13", "-t", "all"]) == 0
    out = capsys.readouterr().out
    assert "Share this check:" not in out
    assert "no share link: the origin remote is not a github.com repository" in out


def test_share_without_a_remote_says_so(fake_pypi, tmp_path, monkeypatch, capsys):
    work = tmp_path / "work"
    shutil.copytree(ROOT / "tests" / "fixtures" / "uvproj", work)
    monkeypatch.chdir(work)
    assert main(["--share", "--exit-zero", "-p", "3.13", "-t", "all"]) == 0
    out = capsys.readouterr().out
    assert "no share link: no git remote named origin" in out


def test_share_refuses_flags_the_page_cannot_repeat(public_checkout, capsys, fake_pypi):
    _, urls = public_checkout
    with pytest.raises(SystemExit) as done:
        main(["--share", "--json", "-p", "3.13"])
    assert done.value.code == 2
    assert "--share prints one link" in capsys.readouterr().err
    with pytest.raises(SystemExit) as done:
        main(["--share", "--offline", "-p", "3.13"])
    assert done.value.code == 2
    with pytest.raises(SystemExit) as done:
        main(["--share", "--glibc", "2.17", "-p", "3.13", "-t", "all"])
    assert done.value.code == 2
    assert urls == []  # a refused run never asks github.com anything


def test_share_leaves_out_what_the_page_cannot_repeat(public_checkout, capsys, fake_pypi):
    # --ignore changes what the check reads; the page has no setting for it, so --share refuses
    # the run at parse time rather than print a link that checks something else.
    with pytest.raises(SystemExit) as done:
        main(["--share", "--exit-zero", "-p", "3.13", "-t", "all", "--ignore", "numpy"])
    assert done.value.code == 2
    assert "checker page can repeat exactly" in capsys.readouterr().err


def test_share_sends_no_package_names(public_checkout, capsys, fake_pypi, monkeypatch):
    # The only URLs the run opens are the index lookups and the one api.github.com request:
    # no package name ever goes anywhere else. --no-cache, so every lookup is a fetch the fixture sees.
    from wheelgap import pypi

    _, urls = public_checkout
    assert main(["--share", "--no-cache", "--exit-zero", "-p", "3.13", "-t", "all"]) == 0
    out = capsys.readouterr().out
    assert f"Share this check: {CHECKER}?repo=Owner/Name&lock=uv.lock&py=3.13&t={PLATFORMS}" in out
    # Whatever the run looked up went to the index alone; github.com saw exactly one request
    # (OWNER/NAME, no package name in it).
    assert all(u.startswith(pypi.index_url() + "/") for u in fake_pypi)
    assert urls == ["https://api.github.com/repos/Owner/Name"]


def test_the_rules_move_the_action_helper_keeps_working(public_checkout, capsys, fake_pypi):
    # The Action's step runs scripts/action_share_link.py on the runner's Python (3.9+, no package
    # install): it loads src/wheelgap/share.py by path. End to end, as the step calls it.
    work, _ = public_checkout
    assert main(["--json", "--exit-zero", "-p", "3.13", "-t", "all"]) == 0
    report = json.loads(capsys.readouterr().out)
    env = {
        "WHEELGAP_SHARE": "true",
        "WHEELGAP_REPO_PRIVATE": "false",
        "WHEELGAP_SERVER_URL": "https://github.com",
        "WHEELGAP_REPO": "Owner/Name",
        "PATH": __import__("os").environ.get("PATH", ""),
    }
    done = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "action_share_link.py"), "-p", "3.13", "-t", "all"],
        input=json.dumps(report),
        capture_output=True,
        text=True,
        check=True,
        env=env,
        cwd=work,
    )
    assert done.stdout.strip() == f"{CHECKER}?repo=Owner/Name&lock=uv.lock&py=3.13&t={PLATFORMS}"


def test_the_link_only_for_targets_the_page_keeps(public_checkout, capsys, fake_pypi):
    # pyodide or a Python the page has no wheel set for leaves no link (targets() refuses).
    _, _ = public_checkout
    assert main(["--share", "--exit-zero", "-p", "3.13", "-t", "linux-armv7l"]) == 0
    out = capsys.readouterr().out
    assert "Share this check:" not in out
    assert "no share link: this run's targets or input can't be repeated on the checker page" in out


def test_share_of_a_single_file_input(public_checkout, capsys, fake_pypi):
    work, _ = public_checkout
    assert main(["--share", "--exit-zero", "uv.lock", "-p", "3.13", "-t", "all"]) == 0
    out = capsys.readouterr().out
    assert f"Share this check: {CHECKER}?repo=Owner/Name&lock=uv.lock&py=3.13&t={PLATFORMS}" in out
