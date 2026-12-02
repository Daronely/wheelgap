"""`wheelgap lockdown` (`--lockdown`): the installer settings that stop every package from building from source at
install time, except the ones that have to, the way pnpm's allowlist stops dependency install scripts.

Building an sdist runs the package's own build code on the machine that installs it. uv and pip can refuse to:

- uv: `no-build = true` in `[tool.uv]`, with each package that must still build in `no-binary-package`. uv lets a
  package in no-binary-package build under no-build, and never gives it a wheel (BuildOptions.no_build_package and
  no_binary_package, uv 0.13.1). uv still builds the project's own workspace members under no-build (Lock::to_dist:
  "allow virtual packages and first-party workspace members"), but not a git, path, directory or sdist-URL
  dependency, so those must be listed too.
- pip (a requirements file): `--only-binary :all:`, then `--no-binary NAME` for each package that must still build.
  The order matters to pip: `--only-binary :all:` empties the no-binary list (FormatControl.handle_mutual_excludes),
  so a `--no-binary NAME` before it is dropped. uv pip reads the same two lines in either order. --only-binary only
  covers what pip finds on an index: pip still builds a requirement given by path, URL or `-e`. uv pip refuses to
  build a path or URL requirement under it (not an editable one) unless --no-binary names it.

Checked with pip 26.0.1 and uv 0.13.1 on throwaway packages.

Because the listed packages never get a wheel, a package with a wheel on some targets and a build on others can't be
allowed exactly: listing it would make it build everywhere (needing a compiler where a wheel works today). Those are
reported apart, with --fix's way out, and the plan is incomplete until they're fixed. So is any package wheelgap
couldn't look up: the plan is never a guess.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field

from packaging.utils import canonicalize_name

from . import fix
from .check import Row, Status
from .sources import Source, SourceError
from .targets import PLATFORMS, Target

UV, PIP = "uv", "pip"
# Non-index packages in a uv.lock that uv builds from their own source unless no-build stops it.
_UV_SOURCE_TREES = ("git", "path", "directory", "url", "editable")


@dataclass
class Build:
    """A package that builds from source at install on `on`."""

    name: str
    version: str | None
    on: list[Target] = field(default_factory=list)
    wheel_on: list[Target] = field(default_factory=list)  # targets where it installs a wheel instead
    direct: str | None = None  # a non-index package (git, path, url, editable): built from its own source


@dataclass
class Plan:
    installer: str  # UV or PIP
    file: str  # where the settings go
    targets: list[Target]  # the targets the plan holds for (those that can build from source)
    allowed: list[Build] = field(default_factory=list)  # must still build: listed by name
    split: list[Build] = field(default_factory=list)  # a wheel on some targets, a build on others
    unknown: list[str] = field(default_factory=list)  # couldn't be looked up: the plan can't be sure
    missing: list[Build] = field(default_factory=list)  # no wheel and no sdist on `on`: fails either way
    direct: list[Build] = field(default_factory=list)  # requirements: path, URL and -e lines pip builds anyway

    @property
    def complete(self) -> bool:
        return not self.split and not self.unknown

    def settings(self) -> list[str]:
        """The lines to add: every listed name is a PEP 508 name, so it needs no TOML escaping beyond json.dumps."""
        names = sorted({b.name for b in self.allowed}, key=str.lower)
        if self.installer == UV:
            lines = ["[tool.uv]", "no-build = true"]
            if names:
                lines.append(f"no-binary-package = [{', '.join(json.dumps(n) for n in names)}]")
            return lines
        return ["--only-binary :all:", *(f"--no-binary {n}" for n in names)]


def check_input(sources: list[Source]) -> Source:
    """The one input --lockdown can write settings for, or a SourceError saying why not. Decided before any lookup."""
    if len(sources) != 1:
        raise SourceError(
            f"--lockdown writes the settings for one input, not {len(sources)} ({', '.join(s.label for s in sources)})"
        )
    source = sources[0]
    if source.kind not in (UV, "requirements") or (source.kind == UV and source.uv_script is not None):
        raise SourceError(
            f"--lockdown writes settings for a project's uv.lock or a requirements file, not {source.label}"
        )
    if set_already := sorted({p.name for p in _packages(source) if p.no_binary or p.only_binary}, key=str.lower):
        how = "[tool.uv] build settings" if source.kind == UV else "--only-binary or --no-binary lines"
        raise SourceError(
            f"{source.label}: its {how} already apply to {', '.join(set_already[:3])}"
            f"{', …' if len(set_already) > 3 else ''}; --lockdown plans from an input without them, so remove them "
            "first (or run without --lockdown to check the input as it is)"
        )
    return source


def _packages(source: Source) -> list:
    return [v for p in source.packages for v in p.variants]


def plan(source: Source, rows: list[Row], targets: list[Target]) -> Plan:
    """What builds where, and what the settings must allow. `rows`: every checked row, --ignore'd ones included,
    since an ignored package still installs."""
    can_build = [t for t in targets if t.builds_sdists]
    if not can_build:
        raise SourceError("--lockdown: none of the targets checked builds from source (Pyodide, iOS and Android don't)")
    if source.kind == UV:
        out = Plan(UV, "pyproject.toml", can_build)
    else:
        out = Plan(PIP, source.shown, can_build)
    by_key: dict[str, list[Row]] = {}
    for r in rows:
        by_key.setdefault(r.package.key, []).append(r)
    for group in by_key.values():
        pkg = group[0].package
        build = Build(pkg.name, pkg.version)
        missing_on: list[Target] = []
        unknown = False
        for t in can_build:
            statuses = {r.results.get(t) for r in group}
            if Status.UNKNOWN in statuses:
                unknown = True
            if Status.SOURCE in statuses:
                build.on.append(t)
            if Status.WHEEL in statuses:
                build.wheel_on.append(t)
            if Status.MISSING in statuses:
                missing_on.append(t)
        versions = {r.package.version for r in group}
        build.version = versions.pop() if len(versions) == 1 else None
        if unknown:
            out.unknown.append(pkg.name)
        elif build.on and build.wheel_on:
            out.split.append(build)
        elif build.on:
            out.allowed.append(build)
        elif missing_on:
            out.missing.append(Build(pkg.name, build.version, on=missing_on))
    skipped = [p for p in _packages(source) if p.skip]
    if source.kind == UV:
        first_party = {source.packages[i].key for i in source.roots}
        wheels = {canonicalize_name(str(p.get("name", ""))): bool(p.get("wheels")) for p in source.uv_packages or []}
        for p in skipped:
            # A path or URL source with wheels in the lock is a wheel; anything else uv builds from source.
            if p.skip in _UV_SOURCE_TREES and p.key not in first_party and not wheels.get(p.key, False):
                out.allowed.append(Build(p.name, p.version, direct=p.skip))
    else:
        out.direct = [Build(p.name, p.version, direct=p.skip) for p in skipped if p.skip in ("path", "url", "editable")]
    for builds in (out.allowed, out.split, out.missing):
        builds.sort(key=lambda b: b.name.lower())
    out.unknown.sort(key=str.lower)
    return out


def _floors(targets: list[Target]) -> str:
    """The libc and macOS versions the targets were checked at: a wheel for a newer one doesn't install on older."""
    floors = []
    families = {PLATFORMS[t.platform][0] for t in targets}
    if "manylinux" in families:
        floors.append("glibc " + ".".join(map(str, targets[0].glibc)))
    if "musllinux" in families:
        floors.append("musl " + ".".join(map(str, targets[0].musl)))
    if "macos" in families:
        floors.append("macOS " + ".".join(map(str, targets[0].macos)))
    return f"; {', '.join(floors)}" if floors else ""


def _count(targets: list[Target]) -> str:
    return "1 target" if len(targets) == 1 else f"{len(targets)} targets"


def _labels(targets: list[Target], multi_py: bool) -> str:
    return ", ".join(t.label(multi_py) for t in targets)


def _where(b: Build, plan: Plan, multi_py: bool) -> str:
    if b.direct:
        return f"built from its {b.direct} source"
    return "builds on every target" if len(b.on) == len(plan.targets) else f"builds on {_labels(b.on, multi_py)}"


def _fix_text(cells: list[fix.Cell], multi_py: bool) -> str:
    """One package's way out on the targets where it builds, from --fix's cells."""
    parts: dict[str, list[Target]] = {}
    for c in cells:
        if c.kind == fix.UPGRADE:
            what = f"upgrade to {c.version}"
        elif c.kind == fix.GAP_WHEEL:
            what = "a gap wheel (unofficial) from wheelgap's index"
        else:
            what = "no fix known"
        parts.setdefault(what, []).append(c.target)
    if len(parts) == 1:
        return next(iter(parts))
    return "; ".join(f"{what} on {_labels(on, multi_py)}" for what, on in parts.items())


def _cells(b: Build, fix_cells: list[fix.Cell] | None) -> list[fix.Cell]:
    on, key = set(b.on), canonicalize_name(b.name)
    return [c for c in fix_cells or [] if c.row.package.key == key and c.target in on]


def text_lines(
    plan: Plan,
    multi_py: bool,
    fix_cells: list[fix.Cell] | None,
    code: Callable[[str], str] = str,
    warn: Callable[[str], str] = str,
    dim: Callable[[str], str] = str,
) -> list[str]:
    out: list[str] = []
    builds = plan.allowed + plan.split
    n = len(builds)
    if n:
        what = "1 package builds" if n == 1 else f"{n} packages build"
        out.append(f"{what} from source when installed, running {'its' if n == 1 else 'their'} own build code:")
        width = max(len(f"{b.name} {b.version or ''}".strip()) for b in builds)
        for b in builds:
            name = f"{b.name} {b.version or ''}".strip().ljust(width)
            if b in plan.split:
                if fix_cells is None:  # offline: --lockdown turns --fix on otherwise
                    way = "a way out needs PyPI: run without --offline"
                elif cells := _cells(b, fix_cells):
                    way = _fix_text(cells, multi_py)
                else:
                    way = "no fix looked up"
                out.append(f"  {name}  {_where(b, plan, multi_py)}, a wheel elsewhere → {way}")
            else:
                out.append(f"  {name}  {_where(b, plan, multi_py)} → allowed below")
    else:
        out.append(f"No package builds from source on the {_count(plan.targets)} checked.")
    out.append("")
    if plan.installer == UV:
        out.append("To stop every other package from building, add this to pyproject.toml:")
    else:
        out.append(f"To stop every other package from building, add these lines to {plan.file}, in this order:")
    out.append("")
    out.extend(f"  {code(line)}" for line in plan.settings())
    out.append("")
    if plan.allowed:
        listed = "no-binary-package" if plan.installer == UV else "--no-binary"
        out.append(dim(f"A package in {listed} still builds, and always from source."))
    if plan.split:
        one = len(plan.split) == 1
        it, has, verb = ("it", "has", "builds") if one else ("them", "have", "build")
        out.append(
            warn(
                f"! Not complete: {', '.join(b.name for b in plan.split)} {has} a wheel on some targets and "
                f"{verb} on others. Listing {it} would make {it} build everywhere, so give {it} a wheel first "
                f"(the way out is above); until then these settings refuse to build {it}."
            )
        )
    if plan.unknown:
        out.append(
            warn(
                f"! Not complete: couldn't look up {', '.join(plan.unknown)}, so wheelgap can't say whether "
                f"{'it builds' if len(plan.unknown) == 1 else 'they build'}."
            )
        )
    if plan.missing:
        names = ", ".join(f"{b.name} ({_labels(b.on, multi_py)})" for b in plan.missing[:5])
        if len(plan.missing) > 5:
            names += f" and {len(plan.missing) - 5} more"
        out.append(warn(f"! No wheel and no sdist, so these fail to install with or without the settings: {names}."))
    if plan.direct:
        names = ", ".join(b.name for b in plan.direct)
        out.append(
            dim(
                f"pip still builds the requirements given by path, URL or -e, whatever --only-binary says: {names}. "
                "uv pip refuses to build a path or URL one under these settings unless a --no-binary line names it."
            )
        )
    out.append(
        dim(
            f"These hold for the {_count(plan.targets)} checked "
            f"({_labels(plan.targets, multi_py)}{_floors(plan.targets)}). "
            "On another platform, Python or an older glibc, a package may need a build these settings refuse: check "
            "every target you install on (-t, -p, --glibc, or [tool.wheelgap])."
        )
    )
    out.append(
        dim(
            'Once they\'re in, `wheelgap --fail-on missing` (or fail-on = "missing" in [tool.wheelgap]) is the gate: '
            "the packages listed still show as source, and a change that adds one needing a build shows as missing "
            "and fails it."
        )
    )
    return out


def to_json(plan: Plan, multi_py: bool, fix_cells: list[fix.Cell] | None) -> dict[str, object]:
    def build_json(b: Build) -> dict[str, object]:
        out: dict[str, object] = {"name": b.name, "version": b.version}
        if b.direct:
            out["source"] = b.direct
        else:
            out["builds_on"] = [t.label(multi_py) for t in b.on]
        return out

    return {
        "complete": plan.complete,
        "installer": plan.installer,
        "file": plan.file,
        "settings": "\n".join(plan.settings()) + "\n",
        "targets": [t.label(multi_py) for t in plan.targets],
        "allowed": [build_json(b) for b in plan.allowed],
        "split": [
            {
                **build_json(b),
                "wheel_on": [t.label(multi_py) for t in b.wheel_on],
                "fix": {c.target.label(multi_py): fix.to_json(c) for c in _cells(b, fix_cells)}
                if fix_cells is not None
                else None,
            }
            for b in plan.split
        ],
        "unknown": plan.unknown,
        "missing": [
            {"name": b.name, "version": b.version, "on": [t.label(multi_py) for t in b.on]} for b in plan.missing
        ],
        "direct": [{"name": b.name, "source": b.direct} for b in plan.direct],
    }
