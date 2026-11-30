# wheelgap for Claude Code

This plugin adds the `check-wheels` skill. It teaches Claude to find the Python dependencies that have no prebuilt
wheel for the platforms a project ships to (Linux ARM64, Alpine/musl, Windows on ARM, macOS, free-threaded Python,
Pyodide, iOS and Android), and to suggest the release or gap wheel that fixes each one. Claude uses it when a build
fails with "Failed building wheel for", when you move to ARM, Alpine or a new Python, or when you ask whether your
dependencies will install somewhere.

## What it runs and fetches

- It runs `uvx wheelgap` (the [wheelgap](https://pypi.org/project/wheelgap/) package from PyPI, MIT licensed), which
  needs [uv](https://docs.astral.sh/uv/).
- wheelgap reads your lockfile, requirements file, `pyproject.toml` or Dockerfile on your machine. It never uploads
  your files. A lockfile that records its files (`uv.lock`, `pylock.toml`, `poetry.lock`, `pdm.lock`) is checked
  offline; other inputs look package names up on PyPI's JSON API, or on the index you configure.
- With `--fix`, it also reads the gap wheel list from wheelgap.github.io, a request that names no package.
- Only with `--notes`, `--conda-forge` or `--piwheels` does it send the names of packages with gaps elsewhere: to
  wheelgap.github.io for the tracker's notes, to anaconda.org, or to piwheels.org.

It reads nothing personal and keeps no data beyond a local cache of what it looked up. Docs:
https://wheelgap.github.io/wheelgap/
