"""Fetch the 16x16 bitmap font used for the Chinese glyphs.

The project deliberately does **not** vendor the font: it is 9.7 MB, GPL-2.0
*with font exception*, and only a few dozen glyphs ever reach a ROM build.  This
script downloads the upstream ``UnifontExMono-16.bdf`` release artifact from
GitHub into ``tools/.cache/`` (git-ignored) and prints its size and SHA-256 so a
build can be reproduced or audited.

Upstream: https://github.com/stgiga/UnifontEX (build of GNU Unifont 15.0.06)
GNU Unifont: https://unifoundry.com/unifont/  (GPL-2.0+ with font exception)
"""

from __future__ import annotations

import hashlib
import os
import sys

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache")
TARGET = os.path.join(CACHE_DIR, "UnifontExMono-16.bdf")
URL = ("https://raw.githubusercontent.com/stgiga/UnifontEX/main/"
       "UnifontExMono-16.bdf")
MIRROR_TARBALL = "https://codeload.github.com/stgiga/UnifontEX/tar.gz/refs/heads/main"


def fetch(force: bool = False) -> str:
    os.makedirs(CACHE_DIR, exist_ok=True)
    if os.path.exists(TARGET) and not force:
        print(f"cached: {TARGET}")
        return TARGET

    data = None
    try:
        import urllib.request
        req = urllib.request.Request(URL, headers={"User-Agent": "dl380-font-fetch/1.0"})
        with urllib.request.urlopen(req, timeout=600) as fh:
            data = fh.read()
    except Exception as exc:                       # noqa: BLE001
        print(f"direct download failed ({exc}); trying the repository tarball",
              file=sys.stderr)
        data = _from_tarball()

    with open(TARGET, "wb") as fh:
        fh.write(data)
    print(f"saved {TARGET} ({len(data)} bytes)")
    print(f"sha256 {hashlib.sha256(data).hexdigest()}")
    return TARGET


def _from_tarball() -> bytes:
    """Fallback: pull the whole repo tarball (≈150 MB) and extract the BDF."""
    import io
    import tarfile
    import urllib.request

    req = urllib.request.Request(MIRROR_TARBALL, headers={"User-Agent": "dl380-font-fetch/1.0"})
    with urllib.request.urlopen(req, timeout=1800) as fh:
        raw = fh.read()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        for member in tar.getmembers():
            if member.name.endswith(".bdf"):
                return tar.extractfile(member).read()
    raise RuntimeError("no .bdf in upstream tarball")


def main(argv):
    force = "--force" in argv
    path = fetch(force=force)
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
