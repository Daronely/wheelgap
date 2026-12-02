"""--lockdown / `wheelgap lockdown`: the settings that stop packages from building from source at install time.

What the settings do was checked with uv 0.13.1 and pip 26.0.1 on throwaway packages (see lockdown.py's docstring);
these tests pin what wheelgap prints for them, offline or against the fake index."""

import json

import pytest
from conftest import FAKE_INDEX
from test_cli import _assert_matches_output_schema, run

from wheelgap import lockdown
from wheelgap.check import Row, Status
from wheelgap.sources import Package, Source
from wheelgap.targets import build_targets

REG = 'source = { registry = "https://pypi.org/simple" }'


def _pkg(name, version, *, sdist=True, wheels=(), source=REG, deps=()):
    text = f'[[package]]\nname = "{name}"\nversion = "{version}"\n{source}\n'
    if deps:
        text += "dependencies = [" + ", ".join(f'{{ name = "{d}" }}' for d in deps) + "]\n"
    if sdist and source == REG:
        url = f"https://files.pythonhosted.org/packages/aa/{name}-{version}.tar.gz"
        text += f'sdist = {{ url = "{url}", hash = "sha256:00", size = 1 }}\n'
    if wheels:
        items = ", ".join(
            f'{{ url = "https://files.pythonhosted.org/packages/aa/{w}", hash = "sha256:00", size = 1 }}'
            for w in wheels
        )
        text += f"wheels = [{items}]\n"
    return text + "\n"


def _uv_project(tmp_path, *packages, members=None):
    head = 'version = 1\nrequires-python = ">=3.12"\n\n'
    if members:
        head += "[manifest]\nmembers = [" + ", ".join(f'"{m}"' for m in members) + "]\n\n"
    (tmp_path / "uv.lock").write_text(head + "".join(packages), encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "app"\nversion = "0"\n', encoding="utf-8")
    return str(tmp_path / "uv.lock")


def _app(*deps):
    return _pkg("app", "0", source='source = { editable = "." }', deps=deps)


LINUX_WIN = ["-p", "3.13", "-t", "linux-x86_64,win-amd64"]


def test_uv_lock_lists_only_what_must_build(capsys, tmp_path):
    lock = _uv_project(
        tmp_path,
        _app("sdistonly", "haswheel", "gitdep", "lib", "localwheel", "localdir"),
        _pkg("sdistonly", "1.0"),
        _pkg("haswheel", "2.0", wheels=["haswheel-2.0-py3-none-any.whl"]),
        _pkg("gitdep", "0.1", source='source = { git = "https://github.com/example/gitdep?rev=abc#abc" }'),
        # A workspace member: uv builds it under no-build, so it isn't listed.
        _pkg("lib", "0.1", source='source = { editable = "lib" }'),
        # A path source the lock records a wheel for is a wheel; a directory is built.
        _pkg(
            "localwheel",
            "1.0",
            source='source = { path = "dist/localwheel-1.0-py3-none-any.whl" }',
            wheels=["localwheel-1.0-py3-none-any.whl"],
        ),
        _pkg("localdir", "1.0", source='source = { directory = "../localdir" }'),
        members=["app", "lib"],
    )
    code, out, _ = run(capsys, "lockdown", lock, *LINUX_WIN, "--offline")
    assert code == 0
    assert '  [tool.uv]\n  no-build = true\n  no-binary-package = ["gitdep", "localdir", "sdistonly"]\n' in out
    assert "  sdistonly 1.0  builds on every target → allowed below\n" in out
    assert "gitdep 0.1     built from its git source → allowed below" in out
    assert "haswheel" not in out and "localwheel" not in out and " lib " not in out
    assert "! Not complete" not in out


def test_subcommand_and_flag_print_the_same(capsys, tmp_path):
    lock = _uv_project(tmp_path, _app("sdistonly"), _pkg("sdistonly", "1.0"))
    as_command = run(capsys, "lockdown", lock, *LINUX_WIN, "--offline")
    as_flag = run(capsys, lock, *LINUX_WIN, "--offline", "--lockdown")
    assert as_command == as_flag


def test_nothing_builds_turns_every_build_off(capsys, tmp_path):
    lock = _uv_project(tmp_path, _app("haswheel"), _pkg("haswheel", "2.0", wheels=["haswheel-2.0-py3-none-any.whl"]))
    code, out, _ = run(capsys, "lockdown", lock, *LINUX_WIN, "--offline")
    assert code == 0
    assert "No package builds from source on the 2 targets checked.\n" in out
    assert "  [tool.uv]\n  no-build = true\n\n" in out
    assert "no-binary-package" not in out


def test_an_empty_lock_has_nothing_to_plan(capsys, tmp_path):
    code, out, _ = run(capsys, "lockdown", _uv_project(tmp_path), *LINUX_WIN, "--offline")
    assert code == 0
    assert out.endswith("\n\nNo packages to check.\n") and "no-build" not in out


def test_a_package_with_a_wheel_only_somewhere_makes_the_plan_incomplete(capsys, tmp_path):
    lock = _uv_project(
        tmp_path,
        _app("fastlib"),
        _pkg("fastlib", "2.0", wheels=["fastlib-2.0-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl"]),
    )
    code, out, _ = run(capsys, "lockdown", lock, *LINUX_WIN, "--offline")
    assert code == 1
    assert "fastlib 2.0  builds on win-amd64, a wheel elsewhere → a way out needs PyPI: run without --offline" in out
    # Listing it would make it build on Linux too, where it has a wheel: never listed.
    assert "  [tool.uv]\n  no-build = true\n\n" in out
    assert "! Not complete: fastlib has a wheel on some targets and builds on others." in out


def test_an_ignored_package_still_counts(capsys, tmp_path):
    lock = _uv_project(tmp_path, _app("sdistonly"), _pkg("sdistonly", "1.0"))
    _, out, _ = run(capsys, "lockdown", lock, *LINUX_WIN, "--offline", "--ignore", "sdistonly")
    assert 'no-binary-package = ["sdistonly"]' in out


def test_json_matches_the_schema(capsys, tmp_path):
    lock = _uv_project(
        tmp_path,
        _app("sdistonly", "fastlib", "gitdep"),
        _pkg("sdistonly", "1.0"),
        _pkg("fastlib", "2.0", wheels=["fastlib-2.0-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl"]),
        _pkg("gitdep", "0.1", source='source = { git = "https://github.com/example/gitdep?rev=abc#abc" }'),
    )
    code, out, _ = run(capsys, "lockdown", lock, *LINUX_WIN, "--offline", "--json")
    data = json.loads(out)
    _assert_matches_output_schema(data)
    assert code == 1
    assert data["lockdown"] == {
        "complete": False,
        "installer": "uv",
        "file": "pyproject.toml",
        "settings": '[tool.uv]\nno-build = true\nno-binary-package = ["gitdep", "sdistonly"]\n',
        "targets": ["linux-x86_64", "win-amd64"],
        "allowed": [
            {"name": "gitdep", "version": "0.1", "source": "git"},
            {"name": "sdistonly", "version": "1.0", "builds_on": ["linux-x86_64", "win-amd64"]},
        ],
        "split": [
            {
                "name": "fastlib",
                "version": "2.0",
                "builds_on": ["win-amd64"],
                "wheel_on": ["linux-x86_64"],
                "fix": None,
            }
        ],
        "unknown": [],
        "missing": [],
        "direct": [],
    }


def test_requirements_get_only_binary_first_and_the_way_out(capsys, fake_pypi, gap_wheels, monkeypatch, tmp_path):
    # 1.0 has a Linux wheel only; 1.1 adds Windows on ARM.
    monkeypatch.setitem(
        FAKE_INDEX,
        "halfwheel",
        {
            "1.0": ["halfwheel-1.0-cp314-cp314t-manylinux_2_17_x86_64.whl", "halfwheel-1.0.tar.gz"],
            "1.1": [
                "halfwheel-1.1-cp314-cp314t-manylinux_2_17_x86_64.whl",
                "halfwheel-1.1-cp314-cp314t-win_arm64.whl",
                "halfwheel-1.1.tar.gz",
            ],
        },
    )
    reqs = tmp_path / "requirements.txt"
    reqs.write_text("halfwheel==1.0\nnowheels==0.9\n-e ./vendored\n", encoding="utf-8")
    code, out, _ = run(capsys, "lockdown", str(reqs), "-p", "3.14t", "-t", "linux-x86_64,win-arm64")
    assert code == 1
    assert "halfwheel 1.0  builds on win-arm64, a wheel elsewhere → upgrade to 1.1\n" in out
    # pip drops a --no-binary that comes before --only-binary :all:, so the order is part of the answer.
    assert (
        "add these lines to requirements.txt, in this order:\n\n  --only-binary :all:\n  --no-binary nowheels\n\n"
        in out
    )
    assert "pip still builds the requirements given by path, URL or -e, whatever --only-binary says: ./vendored." in out


@pytest.mark.parametrize(
    "inputs,text,message",
    [
        (["uvproj/uv.lock", "uvproj/uv.lock"], None, "writes the settings for one input, not 2"),
        (["poetryproj"], None, "for a project's uv.lock or a requirements file, not poetry.lock"),
        ([], "--only-binary :all:\nfixme==1.0\n", "--lockdown plans from an input without them"),
    ],
)
def test_refuses_inputs_it_cant_write_settings_for(capsys, fixtures, fake_pypi, tmp_path, inputs, text, message):
    if text is not None:
        reqs = tmp_path / "requirements.txt"
        reqs.write_text(text, encoding="utf-8")
        inputs = [str(reqs)]
    else:
        inputs = [str(fixtures / i) for i in inputs]
    code, out, err = run(capsys, "lockdown", *inputs, *LINUX_WIN)
    assert code == 2 and out == ""
    assert message in err


def test_refuses_markdown(capsys, tmp_path):
    with pytest.raises(SystemExit) as e:
        run(capsys, "lockdown", _uv_project(tmp_path, _app()), "--markdown")
    assert e.value.code == 2
    assert "--lockdown has text and --json output, not --markdown" in capsys.readouterr().err


def test_an_unknown_package_makes_the_plan_incomplete():
    targets = build_targets(["3.13"], ["linux-x86_64"])
    known, lost = Package("known", "1.0"), Package("lost", "1.0")
    rows = [Row(known, {targets[0]: Status.SOURCE}), Row(lost, {targets[0]: Status.UNKNOWN})]
    plan = lockdown.plan(Source("requirements.txt", [known, lost], kind="requirements"), rows, targets)
    assert not plan.complete
    assert plan.unknown == ["lost"]
    assert plan.settings() == ["--only-binary :all:", "--no-binary known"]


def test_with_the_settings_in_the_check_is_a_gate(capsys, tmp_path):
    """--fail-on missing passes on the packages the settings let build and fails on a new one that would build."""
    lock = _uv_project(tmp_path, _app("allowed", "newcomer"), _pkg("allowed", "1.0"), _pkg("newcomer", "1.0"))
    _, out, _ = run(capsys, "lockdown", lock, *LINUX_WIN, "--offline")
    settings = out.split("pyproject.toml:\n\n", 1)[1].split("\n\n", 1)[0].replace("  ", "")
    assert settings == '[tool.uv]\nno-build = true\nno-binary-package = ["allowed", "newcomer"]'
    pyproject = tmp_path / "pyproject.toml"
    base = pyproject.read_text(encoding="utf-8")
    pyproject.write_text(base + settings + "\n", encoding="utf-8")
    assert run(capsys, lock, *LINUX_WIN, "--offline", "-q", "--fail-on", "missing")[0] == 0
    # A dependency added later that would need a build: uv refuses it, and so does the gate.
    pyproject.write_text(base + settings.replace(', "newcomer"', "") + "\n", encoding="utf-8")
    code, out, _ = run(capsys, lock, *LINUX_WIN, "--offline", "-q", "--fail-on", "missing")
    assert code == 1 and "1 will build from source, 1 can't install at all" in out
    # And --lockdown won't plan over settings that are already there.
    code, _, err = run(capsys, "lockdown", lock, *LINUX_WIN, "--offline")
    assert code == 2 and "--lockdown plans from an input without them" in err
