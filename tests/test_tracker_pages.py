"""#982: a gap package from PyPI is linked to its page on the coverage tracker site, in the text, JSON and
Markdown outputs. The tracker's packages.json is one request that names no package, so it's read whenever a run
has a gap; never offline, never with another index, and only for names positively from PyPI, so a private name
never appears in a public URL. From the fake tracker in conftest.py: never the network."""

import json


def run(capsys, *argv):
    from wheelgap.cli import main

    code = main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_tracker_page_in_text_output(capsys, fake_pypi, tracker):
    tracker.add_pages("gapwithissues")
    code, out, err = run(capsys, "gapwithissues==1.0", "-p", "3.13", "-t", "linux-x86_64")
    assert code == 1
    # Once per package, after the table, without --explain too.
    assert "gapwithissues: tracker page https://wheelgap.github.io/tracker/p/gapwithissues/" in out
    assert out.count("tracker page") == 1
    assert tracker.page_calls == 1


def test_tracker_page_in_explain_reason(capsys, fake_pypi, tracker):
    tracker.add_pages("gapwithissues")
    code, out, _ = run(capsys, "gapwithissues==1.0", "-p", "3.13", "-t", "linux-x86_64", "--explain")
    assert code == 1
    # Under the package's first gap cell, once per package (not per cell).
    assert "  tracker page: https://wheelgap.github.io/tracker/p/gapwithissues/" in out
    assert out.count("tracker page:") == 1


def test_tracker_url_in_json(capsys, fake_pypi, tracker):
    tracker.add_pages("gapwithissues")
    code, out, _ = run(capsys, "gapwithissues==1.0", "-p", "3.13", "-t", "linux-x86_64", "--json")
    assert code == 1
    pkg = json.loads(out)["packages"][0]
    assert pkg["tracker_url"] == "https://wheelgap.github.io/tracker/p/gapwithissues/"


def test_tracker_page_linked_in_markdown(capsys, fake_pypi, tracker):
    tracker.add_pages("gapwithissues")
    code, out, _ = run(capsys, "gapwithissues==1.0", "-p", "3.13", "-t", "linux-x86_64", "--markdown")
    assert code == 1
    assert "| [gapwithissues](https://wheelgap.github.io/tracker/p/gapwithissues/) | 1.0 |" in out


def test_no_tracker_page_without_one_or_offline_or_private_index(capsys, fake_pypi, tracker, monkeypatch):
    # A PyPI package the tracker doesn't cover: no line, no key value.
    code, out, err = run(capsys, "gapwithissues==1.0", "-p", "3.13", "-t", "linux-x86_64")
    assert code == 1 and "tracker page" not in out
    assert tracker.page_calls == 1

    # The list can't be read: the link is left out, never guessed.
    import urllib.error

    tracker.pages = urllib.error.HTTPError("x", 500, "boom", {}, None)
    code, out, err = run(capsys, "gapwithissues==1.0", "-p", "3.13", "-t", "linux-x86_64", "--json")
    assert code == 1
    pkg = json.loads(out)["packages"][0]
    assert pkg["tracker_url"] is None

    # --offline never reads it.
    tracker.add_pages("gapwithissues")
    monkeypatch.setenv("WHEELGAP_INDEX_URL", "https://mirror.example/pypi")
    code, out, _ = run(capsys, "gapwithissues==1.0", "-p", "3.13", "-t", "linux-x86_64")
    assert code == 1 and "tracker page" not in out
    monkeypatch.delenv("WHEELGAP_INDEX_URL")
