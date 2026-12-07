"""#958: the names each PyTorch index serves, read once per index.

--dockerfile-inputs marks a line that installs with a PyTorch index option `unknown`, because pip may take any
package on the line from either index. But pip only takes a package from the PyTorch index if that index serves
the name at all, and the index's root listing says which names it serves (a small HTML page of anchors, one per
project). With that listing, a name the index doesn't serve is checked on PyPI as usual, and only the names it
does serve stay `unknown`.

The listing only ever narrows the unknowns; it never marks anything fine. One request is sent per index URL, to
the host the Dockerfile itself names, cached on disk like the gap wheel list; a listing that can't be read leaves
every name on the line `unknown`, exactly as before. --offline skips the request the same way.
"""

from __future__ import annotations

import re

from . import cache, pypi

# The root listing is a few kilobytes of anchors (a few hundred names); anything wildly larger is not one.
LISTING_MAX_BYTES = 256 * 1024
LISTING_TIMEOUT = 10.0

# `<a href="torch/">torch</a>`: the project names the index serves, as written.
_ANCHOR = re.compile(r'<a\s+[^>]*href="([A-Za-z0-9][A-Za-z0-9._-]*)/"', re.IGNORECASE | re.ASCII)


def _parse(html: str) -> frozenset[str] | None:
    """The canonical names the listing serves, or None when the page has no anchor at all (not a listing)."""
    names = frozenset(m.group(1).lower().replace("_", "-") for m in _ANCHOR.finditer(html))
    return names or None


def served(index: str, names: list[str], *, offline: bool = False) -> dict[str, bool] | None:
    """For each requirement name, whether the PyTorch index serves it. None: the listing couldn't be read (or
    --offline asked for no request), so nothing is known and every name stays `unknown`. The disk cache answers
    repeats within a day, so one request is sent per index per day at most. Nothing raises."""
    if offline:
        return None
    listing = cache.load_pytorch_names(index)
    if listing is None:
        try:
            html = pypi.fetch_text(f"{index.rstrip('/')}/", LISTING_MAX_BYTES, timeout=LISTING_TIMEOUT, attempts=1)
        except Exception:  # unreachable, not a listing, too large: no answer, no error
            return None
        listing = _parse(html)
        if listing is None:
            return None
        cache.save_pytorch_names(index, sorted(listing))
    return {name: name.lower().replace("_", "-") in listing for name in names}
