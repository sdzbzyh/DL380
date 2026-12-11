"""Run every check that can be run without hardware.

Covers: container round-trip, language tables, glyph baking, string capacity,
the patched image's invariants, and image re-packing.
"""

from __future__ import annotations

import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import bdf
import bios_l10n
import cpqrom
import fontpatch

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILS.append(name)


def main():
    root = os.path.dirname(HERE)
    rom = os.path.join(root, "cp005041", "CPQP2901.92F")
    bdf_path = os.path.join(HERE, ".cache", "UnifontExMono-16.bdf")

    blob = open(rom, "rb").read()
    img, chunks = cpqrom.unpack(blob)

    print("container")
    check("16 chunks", len(chunks) == 16, len(chunks))
    check("1 MiB image", len(img) == 0x100000, hex(len(img)))
    check("bit-exact repack", cpqrom.pack(chunks) == blob)

    print("language tables")
    for t in range(bios_l10n.TABLE_COUNT):
        rows = list(bios_l10n.records(img, t))
        check(f"table {t} has 7 records", len(rows) == 7)
        check(f"table {t} slot field", all(r[3] == t for r in rows))
        check(f"table {t} segment", all(r[1] == bios_l10n.SEGMENT for r in rows))

    stripped = bytearray(img)
    bios_l10n.strip(stripped)
    check("strip leaves no non-English record",
          not bios_l10n.verify(stripped), bios_l10n.verify(stripped))
    check("strip touches only the four language tables",
          sum(1 for i in range(len(img)) if stripped[i] != img[i]) == 20)
    check("English strings untouched",
          stripped[bios_l10n.ENGLISH_START:bios_l10n.ENGLISH_END] ==
          img[bios_l10n.ENGLISH_START:bios_l10n.ENGLISH_END])
    check("structure data untouched",
          stripped[0x3C561:0x3C5E0] == img[0x3C561:0x3C5E0])
    check("no reachable text uses 0x80-0xFF",
          bios_l10n.reachable_high_bytes(stripped) == [],
          bios_l10n.reachable_high_bytes(stripped))

    print("font")
    f = fontpatch
    check("character generator inside VGA ROM",
          f.ATI_ROM_OFFSET <= f.FONT_OFFSET < f.ATI_ROM_OFFSET + f.ATI_ROM_SIZE)
    check("'A' glyph is a real A", img[f.FONT_OFFSET + 0x41 * 16 + 10] == 0xFE
          and img[f.FONT_OFFSET + 0x41 * 16 + 5] == 0x38)
    check("VGA ROM checksum valid", sum(img[0x8A000:0x92000]) & 0xFF == 0)

    if os.path.exists(bdf_path):
        glyph = bdf.lookup(bdf_path, [ord("\u4e2d")])
        rows = glyph.get(ord("\u4e2d"))
        check("font has U+4E2D", rows is not None)
        if rows:
            check("U+4E2D has ink on the middle rows", any(rows[5:11]))
        check("glyph count fits 0x80..0xFF", f.MAX_WIDE_GLYPHS == 64)
    else:
        print("  skip font checks (run tools/get_unifont.py)")

    print("build")
    build = os.path.join(HERE, "_test_cn.bin")
    try:
        mapping, data = __import__("build_cn").build(rom, bdf_path, build, verbose=False)
        check("build produced 1 MiB", len(data) == 0x100000)
        check("patched VGA checksum still valid",
              sum(data[0x8A000:0x92000]) & 0xFF == 0)
        check("English help line intact",
              b"<Enter> to Select Item" in bytes(data[0x38000:0x38200]))
        check("at least 40 glyphs baked", len(mapping) >= 40, len(mapping))
        # every rewritten slot must keep exactly one NUL at the original offset
        bad = []
        for off, orig, _cn in __import__("build_cn").MESSAGES:
            room = len(orig) + 1
            slot = bytes(data[off:off + room])
            if slot[-1] != 0 or 0 in slot[:-1]:
                bad.append(hex(off))
        check("all localised slots keep their terminator", not bad, bad)
        # nothing outside the message slots + font + tables changed
        allowed = [(0x38000, 0x380B6), (0x3C3A0, 0x3C5A0),
                   (0x8C6F2, 0x8D6F2), (0x8A005, 0x8A006),
                   (0x9E300, 0x9F000)]
        stray = [i for i in range(len(img))
                 if data[i] != img[i]
                 and not any(lo <= i < hi for lo, hi in allowed)]
        check("no writes outside the intended areas", not stray,
              [hex(x) for x in stray[:6]])
        # every baked half must differ from the stock accented glyph it replaced
        for ch, (l, r) in list(mapping.items())[:5]:
            check(f"{ch} left half overwritten",
                  data[f.FONT_OFFSET + l * 16:f.FONT_OFFSET + (l + 1) * 16] !=
                  img[f.FONT_OFFSET + l * 16:f.FONT_OFFSET + (l + 1) * 16])
        # re-pack and verify CRCs
        cimg, cchunks = cpqrom.unpack(blob)          # fresh copy of the chunks
        for i, ch in enumerate(cchunks):
            ch.data = bytes(data[i * 0x10000:(i + 1) * 0x10000])
        packed = cpqrom.pack(cchunks)
        back, bchunks = cpqrom.unpack(packed)
        check("packed image round-trips", back == bytes(data))
        check("all chunk CRCs valid", all(c.crc_ok for c in bchunks))
        check("packed size sane", 300_000 < len(packed) < 1_200_000, len(packed))
    finally:
        if os.path.exists(build):
            os.remove(build)

    print()
    if FAILS:
        print(f"{len(FAILS)} check(s) failed: {FAILS}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
