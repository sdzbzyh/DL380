"""Preflight check: does a dumped DL380 G3 BIOS match our assumptions?

The iPXE SoftPaq package is built against one specific flash layout --
the stock P29 image from ``cp005041`` (2004-09-15):

* the NIC shadow-copy instruction at ``0xDCBE9`` still reads
  ``66 BE 00 A0 F7 FF 66 B9 00 40 00 00`` (source flash ``0x7A000``,
  length ``0x4000`` dwords);
* the 86 KB hole at ``0x224F8..0x38000`` is still all ``0xFF``;
* the stock Broadcom PXE ROM at ``0x7A000`` is byte-identical to the
  factory one;
* the flash tables pass :func:`flashtbl.verify_image`.

If the test machine runs a different BIOS revision, any of these can
differ silently, and flashing a container built for another layout is
how machines get hurt.  Dump the machine's current BIOS first (see
``docs/RECOVERY.md`` path D: the read-only DOS reader
``tools/BIOSDUMP.COM`` via iLO virtual floppy, or a factory
``\\cpqsystem\\fwbackup`` file if the machine has one), then:

    python3 tools/preflight_bios.py <dump.bin|.92F>

The dump may be a flat 1 MiB image or a ROMPaq container (auto-detected
by the container magic).  Exit status is 0 only if every check passes;
each failed check is printed with the offset/value seen.  This tool
only reads; it never modifies the dump.
"""

from __future__ import annotations

import argparse
import hashlib
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cpqrom
import flashtbl
import optrom

# Stock P29 facts (cp005041, ROM date 09/15/2004).  The PXE hash covers
# the declared ROM extent 0x7A000..0x7A000+0xF800.
STOCK_PXE_SHA256 = "4636fa18f153e9516598b26ba73582a20404b7bf64bc6ee93fb474a4ac56a322"
STOCK_ROM_DATE = b"09/15/2004"
# 66 BE 00 A0 F7 FF | 66 B9 00 40 00 00 | FC at NIC_COPY_SITE+10.
STOCK_COPY_PREFIX = bytes.fromhex("66be00a0f7ff66b900400000")


def load_image(data: bytes) -> bytes:
    """Accept a flat 1 MiB dump or a ROMPaq container; return the image."""
    if len(data) == optrom.IMAGE_SIZE:
        return data
    try:
        img, _chunks = cpqrom.unpack(data)
    except Exception as exc:
        raise ValueError(
            f"input is neither a {optrom.IMAGE_SIZE:#x}-byte flat image "
            f"nor a readable ROMPaq container: {exc}") from exc
    return img


def check_image(img: bytes) -> list[tuple[str, bool, str]]:
    """Run every assumption check; return (name, ok, detail) rows."""
    rows = []

    def add(name, ok, detail):
        rows.append((name, bool(ok), detail))

    add("image size is 1 MiB", len(img) == optrom.IMAGE_SIZE,
        f"got {len(img):#x}")

    problems = flashtbl.verify_image(img) if len(img) == optrom.IMAGE_SIZE else ["bad size"]
    add("flash tables verify", not problems, "; ".join(problems) or "clean")

    date_hits = img.count(STOCK_ROM_DATE)
    add("stock P29 ROM date present", date_hits == 1,
        f"occurrences of {STOCK_ROM_DATE!r}: {date_hits} (expected exactly 1)")

    site = optrom.NIC_COPY_SITE
    got = img[site:site + len(STOCK_COPY_PREFIX)]
    add("NIC copy site has stock immediates",
        got == STOCK_COPY_PREFIX,
        f"at {site:#x}: {got.hex()} (expected {STOCK_COPY_PREFIX.hex()})")

    pxe = img[optrom.NIC_ROM_OFFSET:optrom.NIC_ROM_OFFSET + optrom.NIC_ROM_SIZE]
    digest = hashlib.sha256(pxe).hexdigest()
    add("stock PXE ROM byte-identical", digest == STOCK_PXE_SHA256,
        f"sha256 {digest[:16]}… (expected {STOCK_PXE_SHA256[:16]}…)")

    try:
        info = optrom.validate_rom(pxe)
        pxe_ok = (info["vendor"], info["device"]) == (0x14E4, 0x16A7)
        pxe_detail = f"vendor/device={info['vendor']:#x}:{info['device']:#x}"
    except Exception as exc:
        pxe_ok, pxe_detail = False, str(exc)
    add("stock PXE header parses as 14E4:16A7", pxe_ok, pxe_detail)

    hole = img[optrom.DEFAULT_SLOT:optrom.DEFAULT_SLOT_END]
    add("free hole is blank (0xFF)", all(b == 0xFF for b in hole),
        f"{optrom.DEFAULT_SLOT:#x}..{optrom.DEFAULT_SLOT_END:#x}, "
        f"non-FF bytes: {sum(1 for b in hole if b != 0xFF)}")

    # The image must not already carry a retargeted copy: pattern search
    # for the stock source immediate must find exactly the one site.
    src_imm = struct.pack("<I", optrom.FLASH_BASE + optrom.NIC_ROM_OFFSET)
    add("stock copy source immediate occurs once",
        img.count(src_imm) == 1, f"occurrences: {img.count(src_imm)}")

    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dump", help="flat 1 MiB BIOS dump or ROMPaq container")
    args = ap.parse_args(argv)

    try:
        img = load_image(Path(args.dump).read_bytes())
    except (OSError, ValueError) as exc:
        print(f"preflight: {exc}", file=sys.stderr)
        return 2

    rows = check_image(img)
    failed = 0
    for name, ok, detail in rows:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
        failed += 0 if ok else 1
    if failed:
        print(f"preflight: {failed} check(s) failed -- do NOT flash the "
              "P29-based package onto this dump's layout", file=sys.stderr)
        return 1
    print("preflight: all checks passed -- dump matches the P29 layout "
          "the package was built against")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
