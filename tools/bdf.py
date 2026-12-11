"""BDF (Glyph Bitmap Distribution Format) reader for 16px CJK glyphs.

Only what the ROM font builder needs: parse ``ENCODING``/``BBX``/``BITMAP``
records and return a normalised 16x16 bitmap per code point.

The glyphs used by this project come from GNU Unifont (via the UnifontEX
build), which is GPLed *with a font exception*; see ``NOTICE.md``.  The font
file itself is never committed here - ``tools/get_unifont.py`` fetches it on
demand and only the handful of glyphs that are actually baked into a ROM end
up in the binary.
"""

from __future__ import annotations

import re


class Glyph:
    __slots__ = ("code", "bbox", "rows")

    def __init__(self, code, bbox, rows):
        self.code = code
        self.bbox = bbox          # (w, h, xoff, yoff)
        self.rows = rows          # list[int], one per scan line, MSB leftmost

    def to_16x16(self, height=16, width=16):
        """Return 16 rows of 16-bit integers, top-aligned in a 16x16 cell."""
        w, h, xo, yo = self.bbox
        # BDF y-offset is the distance from baseline to the bottom row; the
        # top of the cell is row 0.  Unifont puts the baseline at 14 for digits
        # and letters, and CJK glyphs are 15 or 16 rows tall with yo -1 or 0.
        top = height - (yo + h)
        out = [0] * height
        for i, bits in enumerate(self.rows):
            y = top + i
            if not 0 <= y < height:
                continue
            # rows are stored MSB-first, only the low `w` bits are meaningful
            bits &= (1 << w) - 1
            shift = w + xo if xo >= 0 else w
            val = (bits << (height - w - xo)) & 0xFFFF if xo >= 0 else bits & 0xFFFF
            out[y] = val
        return out


def parse(path, wanted=None):
    """Yield Glyph objects from a BDF file.  ``wanted`` filters code points."""
    with open(path, "r", encoding="latin-1", errors="replace") as fh:
        lines = fh.read().splitlines()
    i = 0
    n = len(lines)
    cur = None
    while i < n:
        line = lines[i].strip()
        if line.startswith("STARTCHAR"):
            cur = {"code": None, "bbox": None, "rows": None}
            i += 1
            while i < n and not lines[i].startswith("ENDCHAR"):
                t = lines[i].strip()
                if t.startswith("ENCODING"):
                    cur["code"] = int(t.split()[1])
                elif t.startswith("BBX"):
                    a = t.split()
                    cur["bbox"] = (int(a[1]), int(a[2]), int(a[3]), int(a[4]))
                elif t == "BITMAP":
                    i += 1
                    rows = []
                    while i < n and lines[i].strip() != "ENDCHAR":
                        s = lines[i].strip()
                        if s:
                            rows.append(int(s, 16))
                        i += 1
                    cur["rows"] = rows
                    break
                i += 1
            if cur["code"] is not None and cur["rows"] is not None:
                if wanted is None or cur["code"] in wanted:
                    yield Glyph(cur["code"], cur["bbox"], cur["rows"])
        i += 1


def lookup(path, codepoints, height=16, width=16):
    """Return {codepoint: [16 rows]} for the requested code points."""
    want = set(codepoints)
    out = {}
    for g in parse(path, want):
        out[g.code] = g.to_16x16(height, width)
    return out


if __name__ == "__main__":
    import sys

    path = sys.argv[1]
    text = sys.argv[2] if len(sys.argv) > 2 else "\u4e2d\u6587"
    glyphs = lookup(path, [ord(c) for c in text])
    for ch in text:
        rows = glyphs.get(ord(ch))
        print(ch, "U+%04X" % ord(ch), "found" if rows else "MISSING")
        if rows:
            for r in rows:
                print("  " + "".join("#" if r >> (15 - i) & 1 else "." for i in range(16)))
