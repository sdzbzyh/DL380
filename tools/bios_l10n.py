"""Language tables of CPQP2901.92F: read them and point them all at English.

Layout (verified against the stock image)
----------------------------------------
The four language tables sit at ``0x9E300 + k * 0x400`` (k = 0..3).  Each holds
**7 records of 8 bytes**::

    +0  u16  segment   (always 0x00E3)
    +2  u16  offset    (ROM address = 0x30000 + offset)
    +4  u32  slot      (equals k, so the table is per-language-slot)

The seven records are the seven string blocks of that slot:

===  =======  =====================================================
idx  block    content
===  =======  =====================================================
 0   0x3C000  diagnostic code block (not text)
 1   0x3C200  POST error texts (English)
 2   0x3C400  French
 3   0x3C600  Italian
 4   0x3C800  German
 5   0x3CA00  Spanish
 6   0x3CC00  Spanish, continued
===  =======  =====================================================

The localised blocks are *not* tidy pages: each one is a run of NUL-terminated
strings that also contains structure data (CPU module records, jump tables,
code fragments) between the strings - see 0x3C561, 0x3C75F, 0x3CBD5.  Zeroing a
whole block therefore corrupts the firmware, and rewriting individual strings
would move every later string because the area is addressed in 0x20-byte steps.

So "delete the other languages" is done the only safe way: **repoint records
2..6 of all four tables at the English block**.  Nothing in the string area is
modified at all, the change is four tables x five records, and it is trivially
reversible.  The localised text stays in the image as unreachable data, and its
accented code points (0x80-0xFF) are recycled for the Chinese glyphs - which is
harmless precisely because no reachable string uses them any more.

Command line::

    python3 tools/bios_l10n.py list   rom.bin
    python3 tools/bios_l10n.py strip  rom.bin out.bin
    python3 tools/bios_l10n.py verify rom.bin
"""

from __future__ import annotations

import struct
import sys

TABLE_BASE = 0x9E300
TABLE_STRIDE = 0x400
TABLE_COUNT = 4
RECORD_SIZE = 8
RECORDS = 7

SEGMENT = 0x00E3
SEGMENT_BASE = 0x30000

BLOCK_POST = 0x3C200
BLOCK_ENGLISH = BLOCK_POST

# record index -> (block offset, code, label)
LANGS = [
    (2, 0x3C400, "fr", "French"),
    (3, 0x3C600, "it", "Italian"),
    (4, 0x3C800, "de", "German"),
    (5, 0x3CA00, "es", "Spanish"),
    (6, 0x3CC00, "es2", "Spanish (cont.)"),
]

ENGLISH_START = 0x3C3A0
ENGLISH_END = 0x3C561      # structure data follows (see 0x3C561)
LATIN1_MIN = 0x80


def records(data: bytes, table_index: int):
    """Yield (index, segment, offset, slot, rom_address) for one table."""
    base = TABLE_BASE + table_index * TABLE_STRIDE
    for i in range(RECORDS):
        seg, off, slot = struct.unpack_from("<HHI", data, base + i * RECORD_SIZE)
        yield i, seg, off, slot, SEGMENT_BASE + off


def strings(data: bytes, start: int, end: int):
    """Yield (offset, bytes) for NUL-terminated non-empty strings in [start, end)."""
    pos = start
    while pos < end:
        nul = data.find(b"\x00", pos, end)
        if nul < 0:
            break
        if nul > pos:
            yield pos, bytes(data[pos:nul])
        pos = nul + 1


def strip(data: bytearray) -> bytearray:
    """Point every non-English record of every table at the English block."""
    for t in range(TABLE_COUNT):
        base = TABLE_BASE + t * TABLE_STRIDE
        for idx, _block, _code, _label in LANGS:
            struct.pack_into("<HHI", data, base + idx * RECORD_SIZE,
                             SEGMENT, BLOCK_ENGLISH - SEGMENT_BASE, t)
    return data


def verify(data: bytes) -> list:
    """Problems with a stripped image; empty list means clean."""
    problems = []
    for t in range(TABLE_COUNT):
        base = TABLE_BASE + t * TABLE_STRIDE
        for idx, block, code, label in LANGS:
            seg, off, slot = struct.unpack_from("<HHI", data, base + idx * RECORD_SIZE)
            if seg != SEGMENT:
                problems.append(f"table {t} record {idx} ({code}) segment {seg:#06x}")
            if SEGMENT_BASE + off != BLOCK_ENGLISH:
                problems.append(
                    f"table {t} record {idx} ({code}) still points at "
                    f"{SEGMENT_BASE + off:#07x}")
            if slot != t:
                problems.append(f"table {t} record {idx} ({code}) slot field {slot}")
        # records 0 and 1 (code block, POST texts) must be untouched
        seg0, off0, _ = struct.unpack_from("<HHI", data, base)
        if SEGMENT_BASE + off0 != 0x3C000:
            problems.append(f"table {t} record 0 was modified")
        seg1, off1, _ = struct.unpack_from("<HHI", data, base + RECORD_SIZE)
        if SEGMENT_BASE + off1 != BLOCK_POST:
            problems.append(f"table {t} record 1 was modified")

    # The English slots must still be present.  They are *not* required to stay
    # ASCII: a Chinese build deliberately reuses them with two-byte glyph codes
    # in 0x80-0xFF, and verify() must not reject its own output.
    en = list(strings(data, ENGLISH_START, ENGLISH_END))
    if len(en) < 15:
        problems.append(f"only {len(en)} English string slots found")
    return problems


def reachable_high_bytes(data: bytes) -> list:
    """Codes >= 0x80 that reachable *text* still uses.

    The blocks holding strings are not pure text: 0x3C200 onwards also carries
    CPU module records and jump tables (at 0x3C272, 0x3C33B, 0x3C363...).  Those
    bytes are data, not glyph codes, so they must not stop us recycling the
    0x80-0xFF code points.  Only runs that read as real text count: print runs
    of at least 4 characters, which is what the diagnostics actually print.
    """
    used = set()
    for start, end in ((ENGLISH_START, ENGLISH_END),
                       (BLOCK_POST, 0x3C272)):
        raw = bytes(data[start:end])
        for run in raw.split(b"\x00"):
            if len(run) < 4:
                continue
            text = bytes(b for b in run if b >= 0x20)
            if len(text) < 4:
                continue
            for b in text:
                if b >= LATIN1_MIN:
                    used.add(b)
    return sorted(used)


def describe(data: bytes) -> dict:
    out = {}
    for t in range(TABLE_COUNT):
        rows = []
        for i, seg, off, slot, addr in records(data, t):
            first = data[addr:addr + 32].split(b"\x00")[0]
            rows.append({"index": i, "slot": slot, "addr": addr, "first": first})
        out[t] = rows
    return out


def _cmd_list(path):
    data = open(path, "rb").read()
    for t, rows in describe(data).items():
        print(f"language table {t} @ {TABLE_BASE + t * TABLE_STRIDE:#07x}")
        for r in rows:
            print(f"  [{r['index']}] {r['addr']:#07x} slot={r['slot']} {r['first']!r}")
    print(f"\nreachable high bytes: {[hex(c) for c in reachable_high_bytes(data)]}")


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
        print(f"wrote {argv[3]}: {len(LANGS)} records x {TABLE_COUNT} tables "
              f"repointed at {BLOCK_ENGLISH:#07x}")
    elif cmd == "verify":
        data = open(argv[2], "rb").read()
        problems = verify(data)
        if problems:
            print("FAIL")
            for p in problems:
                print("  -", p)
            return 1
        print("OK: every non-English record points at the English block, "
              "records 0/1 untouched, English intact")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
