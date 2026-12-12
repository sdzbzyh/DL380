"""Run every check that can be run without hardware.

Covers: container round-trip, language tables, glyph baking, string capacity,
the patched image's invariants, image re-packing, the flash descriptor tables,
and the option-ROM placement machinery.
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
import flashtbl
import fontpatch
import optrom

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

    print("flash tables")
    # The BIOS programs its own FWH through these tables; a build that damages
    # them cannot be flashed back, so they are part of the build contract.
    tables = flashtbl.decode_flash_tables(img)
    check("both CPQFLSH tables found", len(tables) == 2, sorted(tables))
    for off, t in tables.items():
        blk = t.get("block") or {}
        check(f"table {off:#07x} block decodes", "error" not in blk,
              blk.get("error"))
    unlock = flashtbl.unlock_sequence(img)
    check("unlock is D0 then DC on 0E11:B203 config 0x28",
          unlock == [(0x0E11, 0xB203, 0x28, 0xD0),
                     (0x0E11, 0xB203, 0x28, 0xDC)], unlock)
    check("stock image passes flashability checks",
          flashtbl.verify_image(img) == [], flashtbl.verify_image(img))

    print("option ROMs")
    for off, size, vendor, device, what in optrom.SHIPPED_ROMS:
        if vendor is None:
            continue
        info = optrom.validate_rom(img[off:off + size])
        check(f"{what} is 55AA + checksum-clean", info["size"] == size)
        check(f"{what} PCI id matches", (info["vendor"], info["device"]) ==
              (vendor, device), (hex(info["vendor"]), hex(info["device"])))
    nic = optrom.validate_rom(img[0x7A000:0x7A000 + optrom.NIC_ROM_SIZE])
    check("NIC ROM is the Broadcom PXE", (nic["vendor"], nic["device"]) ==
          (0x14E4, 0x16A7), (hex(nic["vendor"]), hex(nic["device"])))
    check("NIC copy source is 0xFFF7A000",
          optrom.NIC_COPY_SITE == 0xDCBE9 and
          img[0xDCBEB:0xDCBEF] == b"\x00\xa0\xf7\xff")
    slots = optrom.find_slots(img, min_size=0x8000)
    check("the 86 KB hole survives", any(s == 0x224F8 and n >= 0x8000
                                         for s, n in slots), slots[:4])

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
        check("localised build is still flashable",
              flashtbl.verify_image(bytes(data)) == [],
              flashtbl.verify_image(bytes(data)))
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
