"""The checker link the Action puts at the end of a public repository's job summary.

The link must rerun exactly this check on the repo checker page, or not be there at all. All the
rules live in `src/wheelgap/share.py` (#991 built them for the Action; #995 moved them into the
package so the CLI's `--share` and the MCP's `share_url` build links the same way). This script is
the thin runner the Action's step calls on the runner's own Python (3.9+): it loads that one file
by path, without the package (whose `__init__` needs Python 3.11 and `packaging`, neither of which
a bare runner has), so there is exactly one copy of the rules.

`--check ARGS...` exits 0 when the inputs and args allow a link, so the step can skip the `--json`
run otherwise. `ARGS...` with that run's JSON on stdin prints the link, or nothing.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "wheelgap_share_standalone", Path(__file__).resolve().parent.parent / "src" / "wheelgap" / "share.py"
)
assert _spec is not None and _spec.loader is not None
share = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = share
_spec.loader.exec_module(share)  # share.py's `from . import pypi` fails here; it degrades to None


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--check"]:
        return 0 if share.allowed(argv[1:], os.environ) else 1
    try:
        report = json.load(sys.stdin)
    except ValueError:
        return 0
    item = share.the_input(argv)
    url = (
        share.share_url(report, repo=os.environ["WHEELGAP_REPO"], item=item, environ=os.environ)
        if isinstance(report, dict) and item is not None
        else None
    )
    if url:
        print(url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
