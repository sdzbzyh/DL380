"""Language tables of CPQP2901.92F: enumerate, strip, and re-point.

The system BIOS stores every on-screen string in fixed 0x200-byte *message
blocks* in the main POST code and resolves them through **language tables**.
A table is 7 eight-byte records at ``0x9E300 + slot * 0x400``::

    +0  u16 segment   (always 0x00E3)
    +2  u16 offset    (ROM address = 0x30000 + offset)
    +4  u32           (the slot number, 0..3)

The seven records are the seven language columns in a fixed order::

    idx  block    content
    ---  -------  ---------------------------------------------
     0   0x3C000  diagnostic code block (not localised)
     1   0x3C200  POST error texts (English only)
     2   0x3C400  French
     3   0x3C600  Italian
     4   0x3C800  German
     5   0x3CA00  Spanish
     6   0x3CC00  Spanish (continued)

Stripping a language is therefore nothing but rewriting records 2..6 of all
four tables so that they point at the English block (0x3C000 / 0x3C200).  The
localised blocks themselves are then zeroed, which frees the 0x80..0xFF half of
the VGA code page for the Chinese glyphs baked by :mod:`fontpatch`.

Command line::

    python3 tools/bios_l10n.py list    rom.bin
    python3 tools/bios_l10n.py strip   rom.bin out.bin
    python3 tools/bios_l10n.py verify  rom.bin
"""

from __future__ import annotations

import os
import struct
import sys

TABLE_BASE = 0x9E300
TABLE_STRIDE = 0x400
TABLE_COUNT = 4
RECORD_SIZE = 8
RECORDS = 7

SEGMENT = 0x00E3
SEGMENT_BASE = 0x30000

BLOCK_SIZE = 0x200
BLOCK_CODE = 0x3C000          # record 0: diagnostic code block
BLOCK_POST = 0x3C200          # record 1: POST error texts (English)
BLOCK_ENGLISH = BLOCK_POST

LANGS = [
    # (record_index, block_offset, code, name)
    (2, 0x3C400, "fr", "French"),
    (3, 0x3C600, "it", "Italian"),
    (4, 0x3C800, "de", "German"),
    (5, 0x3CA00, "es", "Spanish"),
    (6, 0x3CC00, "es2", "Spanish (cont.)"),
]


def records(data: bytes, table_index: int):
    """Yield (index, segment, offset, extra, rom_address) for one language table."""
    base = TABLE_BASE + table_index * TABLE_STRIDE
    for i in range(RECORDS):
        seg, off, extra = struct.unpack_from("<HHI", data, base + i * RECORD_SIZE)
        yield i, seg, off, extra, SEGMENT_BASE + off


def describe(data: bytes) -> dict:
    """Return {slot: [records]} with the first NUL-terminated string of each block."""
    out = {}
    for t in range(TABLE_COUNT):
        rows = []
        for i, seg, off, extra, addr in records(data, t):
            raw = data[addr:addr + 64]
            first = raw.split(b"\x00")[0][:48]
            rows.append({
                "index": i, "seg": seg, "off": off, "slot": extra,
                "addr": addr, "first": first,
            })
        out[t] = rows
    return out


def high_bytes_in_use(data: bytes) -> list:
    """Codes >= 0x80 that the remaining (English) strings still reference.

    Scans the English message block and both English regions of the POST code
    so we never overwrite a glyph the UI still draws.
    """
    used = set()
    for lo, hi in ((BLOCK_CODE, BLOCK_CODE + BLOCK_SIZE),
                   (BLOCK_POST, BLOCK_POST + BLOCK_SIZE),
                   (0x38000, 0x38200)):
        for b in data[lo:hi]:
            if 0x80 <= b <= 0xFF:
                used.add(b)
    return sorted(used)


def strip(data: bytearray) -> bytearray:
    """Point every non-English record at the English block and blank the blocks."""
    for t in range(TABLE_COUNT):
        base = TABLE_BASE + t * TABLE_STRIDE
        for idx, block, _code, _name in LANGS:
            # record 2..6 previously held the localised block; re-point to English
            struct.pack_into("<HHI", data, base + idx * RECORD_SIZE,
                             SEGMENT, BLOCK_ENGLISH - SEGMENT_BASE, t)
    for _idx, block, _code, _name in LANGS:
        data[block:block + BLOCK_SIZE] = b"\x00" * BLOCK_SIZE
    return data


def verify(data: bytes) -> list:
    """Return a list of problems: any non-English record still off English."""
    problems = []
    for t in range(TABLE_COUNT):
        base = TABLE_BASE + t * TABLE_STRIDE
        for idx, block, code, name in LANGS:
            seg, off, extra = struct.unpack_from("<HHI", data, base + idx * RECORD_SIZE)
            if SEGMENT_BASE + off != BLOCK_ENGLISH:
                problems.append(
                    f"slot {t} record {idx} ({code}) still points at {SEGMENT_BASE + off:#07x}"
                )
        if extra != t:
            problems.append(f"slot {t} record {idx} slot field is {extra}")
    # the localised blocks must be blank
    for _idx, block, code, name in LANGS:
        if any(data[block:block + BLOCK_SIZE]):
            problems.append(f"block {code} at {block:#07x} is not blank")
    return problems


def _cmd_list(path):
    data = open(path, "rb").read()
    info = describe(data)
    for t, rows in info.items():
        print(f"\n== language table {t} @ {TABLE_BASE + t * TABLE_STRIDE:#07x}")
        for r in rows:
            print(f"  [{r['index']}] seg={r['seg']:#06x} off={r['off']:#06x} "
                  f"-> {r['addr']:#07x} slot={r['slot']}  {r['first']!r}")
    print(f"\nhigh codes still used by English: "
          f"{[hex(c) for c in high_bytes_in_use(data)]}")


def _read_offset_arg(argv):
    """Allow the caller to pass the packed container instead of a raw image."""
    src = argv[1]
    data = open(src, "rb").read()
    return data


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    cmd = argv[1]
    if cmd == "list":
        _cmd_list(argv[2])
    elif cmd == "strip":
        data = bytearray(open(argv[2], "rb").read())
        strip(data)
        open(argv[3], "wb").write(data)
        print(f"wrote {argv[3]}: all non-English records re-pointed at "
              f"{BLOCK_ENGLISH:#07x}, localised blocks zeroed")
    elif cmd == "verify":
        data = open(argv[2], "rb").read()
        problems = verify(data)
        if problems:
            print("FAIL")
            for p in problems:
                print("  -", p)
            return 1
        print("OK: no non-English language record remains")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
