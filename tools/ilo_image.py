"""Structural analysis of HP iLO 1 firmware images (e.g. ilo196.bin).

Everything here is *read only* and best effort.  The findings for
``cp023366/ilo196.bin`` (iLO 1.96, 2 MiB) are:

  * 2 MiB total, last 0x96000 bytes are 0xFF padding.
  * Sub-images start with a 24 byte header:

        +0x00  u8[6]  magic     22 06 f8 01 01 00
        +0x04  u16    sequence / flags   (0x0001, 0x0002, 0x001d ...)
        +0x08  u32    zero
        +0x10  u32    0x00034464      (role id seen in all four)
        +0x14  u32    load offset?    (0x00020000, 0x001d0000 ...)
        +0x18  u32    0x00004c91      (constant)
        +0x1c  u32    0x00010000      (constant)
        +0x20  char[16] build date    ("Apr 16 2014")

  * ``0x000000`` boot block, ThreadX RTOS for NEC V850, self-describing
    strings ("inflate", "Image validated", "Programming part", "Unsupported
    flash").  Build stamp "Oct  2 2006".
  * ``0x010000`` and ``0x030000`` signed images with build date 2014-04-16.
  * ``0x130000`` legacy block from 2002 (OpenSSL-class strings earlier in
    the image).
  * "1.96" itself only exists in the softpaq metadata (cp023366.xml); the
    image carries no plain version string.

The image is signature checked by the boot block ("Image validated", "no go")
and iLO 1 has no recovery switch, so this tool deliberately does not attempt
to modify or repack anything.
"""

from __future__ import annotations

import collections
import math
import re
import struct

IMG_MAGIC = b"\x22\x06\xf8\x01\x01\x00"


class Header:
    __slots__ = ("offset", "seq", "role", "load", "date")

    def __repr__(self):
        return ("Header(@0x%06x seq=0x%04x role=0x%08x load=0x%08x date=%r)"
                % (self.offset, self.seq, self.role, self.load, self.date))


def find_headers(data: bytes) -> list[Header]:
    out = []
    for m in re.finditer(re.escape(IMG_MAGIC), data):
        o = m.start()
        if o + 0x30 > len(data):
            continue
        seq = struct.unpack_from("<H", data, o + 4)[0]
        role = struct.unpack_from("<I", data, o + 0x10)[0]
        load = struct.unpack_from("<I", data, o + 0x14)[0]
        raw_date = data[o + 0x20:o + 0x30].split(b"\0", 1)[0]
        h = Header()
        h.offset = o
        h.seq = seq
        h.role = role
        h.load = load
        h.date = raw_date.decode("ascii", "replace").strip()
        out.append(h)
    return out


def regions(data: bytes, block: int = 0x10000) -> list[dict]:
    """Per-block entropy / fill map, useful to spot padding and structure."""
    out = []
    for off in range(0, len(data), block):
        blk = data[off:off + block]
        if not blk:
            break
        c = collections.Counter(blk)
        n = len(blk)
        ent = -sum(v / n * math.log2(v / n) for v in c.values())
        fill = blk[0] if len(c) == 1 else None
        out.append({"offset": off, "entropy": round(ent, 2), "fill": fill,
                    "header": blk[:6] == IMG_MAGIC})
    return out


def strings(data: bytes, minlen: int = 6) -> list[tuple[int, str]]:
    return [(m.start(), m.group().decode("ascii", "replace"))
            for m in re.finditer(rb"[ -~]{%d,}" % minlen, data)]


def summarize(data: bytes) -> str:
    lines = ["file size: %d (0x%x), 0x%x fill"
             % (len(data), len(data), len(data) - max(
                 i for i, b in enumerate(data) if b != 0xFF) - 1)]
    for h in find_headers(data):
        lines.append("  header %r" % (h,))
    datehits = collections.Counter(s for _, s in strings(data, 8)
                                   if re.match(r"[A-Z][a-z]{2} [ \d]\d \d{4}$", s))
    if datehits:
        lines.append("  build stamps: %s" % dict(datehits))
    return "\n".join(lines)


if __name__ == "__main__":
    import sys

    blob = open(sys.argv[1], "rb").read()
    print(summarize(blob))
    print("\nblock map:")
    for r in regions(blob):
        tag = "HDR" if r["header"] else ("FILL %02x" % r["fill"] if r["fill"] is not None else "")
        print("  0x%06x entropy=%5.2f %s" % (r["offset"], r["entropy"], tag))
