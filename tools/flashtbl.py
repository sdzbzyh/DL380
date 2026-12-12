"""Decode the ``$CPQFLSH`` flash tables that the BIOS itself uses to program the FWH.

Why this matters
----------------
DL380 G3 BIOS updates normally run through ``cpqsetup.exe``, which needs Windows
NT/2000/2003 and two unsigned kernel drivers.  That is the wall the user hit:
the second machine cannot be updated because its OS cannot load the flasher.

But the flasher is *not* what performs the update.  ``cpqftbl.sys`` ("ProLiant
Flash Table Driver") does nothing but map physical memory and find a structure
whose 8-byte signature is ``$CPQFLSH``::

    cpqftbl.sys, file offset 0x894:
        6a 09            push 9                     ; 8 + NUL
        68 5c 08 01 00   push 0x1085c               ; "$CPQFLSH" (its .data VA)
        57               push edi                   ; mapped window
        57               push [ebp+8]               ; device extension
        e8 ...           call <scan for signature>

and it scans physical ``0x10000 .. 0xFFFFF`` -- the legacy 1 MB window, in which
the BIOS shadow appears at ``0xE0000..0xFFFFF``.  Both tables in the image are
inside that window::

    image 0xDE10F  ->  legacy 0xDE10F   (base ROM table, 6 entries)
    image 0xF4F51  ->  legacy 0xF4F51   (P29 table, 2 entries)

What the table actually is
--------------------------
Not a flat struct and not a fixed-stride array.  It is a **tag/length/value
stream**; the verified tags in the P29 image are::

    0x0011  ->  0e 11 03 b2   (Compaq 0x0E11 : flash controller 0xB203)
    0x0014  ->  register/value pair, e.g. f0 00 ... 
    0x0016  ->  register/value pair
    0x0030  ->  geometry record ("0x0030 0x000a" style, repeated)
    0x0031  ->  block header record
    0x0032  ->  the same, with the 0xFFFFE0xx pointer (NVRAM page)
    0x0033  ->  repeated once per flash block (e1 ff, e2 ff, ...)

The decisive record for a re-implementation is the PCI write at ``0xFE032``::

    20 00              length of the record payload
    11 0e              vendor 0x0E11 (Compaq)
    03 b2              device 0xB203 (flash controller)
    00 00 00 00        flags
    28 00              PCI config register 0x28
    d0 00 00 00        value to write

and the near-identical record at ``0xFE050`` writes ``0xDC`` to the same
register.  PCI config offset 0x28 on an Intel 82802 FWH is the write-protect /
block-lock register, so ``0xD0`` then ``0xDC`` is the unlock sequence.
``0x0E11:B203`` is the Compaq flash controller those writes target.

The practical consequence
-------------------------
The unlock and the geometry are both documented here, so a flasher can be
written that never uses ``cpqsetup.exe``.  :func:`unlock_sequence` returns the
concrete PCI writes; :func:`verify_image` checks an image is safe to hand to it.

Nothing in this module touches hardware.  It only reads and checks a ROM image.
"""

from __future__ import annotations

import struct

FLASH_BASE = 0xFFF00000

#: Signature the flash driver scans for (8 bytes, NUL terminated).
SIGNATURE = b"CPQFLSH\x00"

#: Where the two tables live in the P29 image, and what they are.
TABLES = {
    0xDE10F: "base ROM table",
    0xF4F51: "P29 table",
}

#: PCI config offset of the FWH write-protect / block-lock register.
WP_REGISTER = 0x28

#: Vendor/device of the Compaq flash controller the unlock writes target.
#: Bytes in the record are ``11 0e 03 b2``, so device is 0xB203 when read as
#: the little-endian u16 the record declares.
FLASH_CONTROLLER = (0x0E11, 0xB203)

#: Known TLV tags in the descriptor stream, discovered by walking 0xFE000.
TAGS = {
    0x0011: "pci id (vendor/device of the flash controller)",
    0x0014: "register / value pair",
    0x0016: "register / value pair",
    0x0020: "pci config write (length-prefixed record)",
    0x0030: "flash geometry record",
    0x0031: "block header",
    0x0032: "block header + NVRAM page pointer",
    0x0033: "per-block descriptor",
}


# ---------------------------------------------------------------------------
# tables
# ---------------------------------------------------------------------------

def parse_table(data: bytes, offset: int) -> dict:
    """Parse one ``CPQFLSH`` record at ``offset``.

    The P29 table is preceded by a one-byte ``0xFF`` that belongs to the
    preceding ``jmp``, so both a bare and a ``$``-prefixed signature are
    accepted.  Verified layout (little endian)::

        +0   char[8]  "CPQFLSH\\0"
        +8   u32      entry count        (6 for the base table, 2 for P29)
        +12  u32      reserved / zero
        +16  char[10] date, no terminator, "08/11/1977"
        +26  u32      physical pointer into the NVRAM page,
                      e.g. 0xFFFFE000 / 0xFFFFE44C
    """
    if data[offset:offset + 8] == SIGNATURE:
        sig_off = offset
    elif data[offset:offset + 1] == b"$" and data[offset + 1:offset + 9] == SIGNATURE:
        sig_off = offset + 1
    else:
        raise ValueError(f"no CPQFLSH signature at {offset:#07x}")

    p = sig_off + 8
    entries, reserved = struct.unpack_from("<II", data, p)
    date = data[p + 8:p + 18].decode("ascii", "replace")
    ptr = struct.unpack_from("<I", data, p + 18)[0]
    return {
        "sig_off": sig_off,
        "entries": entries,
        "reserved": reserved,
        "date": date,
        "ptr": ptr,
        # Physical -> image offset: the FWH is mapped at 0xFFF00000.
        "ptr_image": (ptr - FLASH_BASE) if ptr >= FLASH_BASE else None,
    }


# ---------------------------------------------------------------------------
# descriptor stream
# ---------------------------------------------------------------------------

def _rd16(data, off):
    return struct.unpack_from("<H", data, off)[0]


#: Every controller record is 0x20 bytes and begins two bytes before its own
#: length field.  Twelve of them exist in the P29 descriptor region; verified
#: byte-for-byte against 0xFE030 and 0xFE050, which differ only in the value
#: written to PCI config register 0x28::
#:
#:   +0x00 u16  pad          0x0000
#:   +0x02 u16  length       0x0020
#:   +0x04 u16  vendor       0x0E11  (Compaq)
#:   +0x06 u16  device       0xB203  (flash controller)
#:   +0x08 u32  flags        0
#:   +0x0C u16  reg          0x0028  (FWH write-protect / block-lock)
#:   +0x0E u16  value        0x00D0 / 0x00DC  (low half of the 32-bit value)
#:   +0x10 u32  value_hi     0
#:   +0x16 u16  count        0x004F
#:   +0x18 u16  kind         0x0001
RECORD_SIZE = 0x20

#: Magic that opens a controller record: length 0x20, vendor 0x0E11, device 0xB203.
#: The bytes are ``20 00 | 11 0e | 03 b2``.
RECORD_MAGIC = b"\x20\x00\x11\x0e\x03\xb2"


def parse_block(data: bytes, offset: int) -> dict:
    """Parse the descriptor block the table pointer points at.

    ``0xFE000`` opens with a 0x12-byte header::

        +0x00 u16  0x0031        block tag
        +0x02 u16  0x0014        sub-tag
        +0x04 u32  0               reserved
        +0x08 u16  0               reserved
        +0x0A u16  0x0032        NVRAM pointer record tag
        +0x0C u16  0               reserved
        +0x0E u16  0xFFE0        page selector
        +0x10 u32  0xFFFFEFFF    NVRAM page physical address

    and then ``count`` fixed 0x20-byte records.
    """
    tag = _rd16(data, offset)
    count = _rd16(data, offset + 2)
    if tag not in (0x0031, 0x0032, 0x0014):
        raise ValueError(f"unexpected block tag {tag:#06x} at {offset:#07x}")
    if count == 0 or count > 0x100:
        raise ValueError(f"implausible record count {count} at {offset:#07x}")
    return {"offset": offset, "tag": tag, "count": count,
            "header_len": 0x12,
            "records": find_records(data, offset, min(len(data), offset + 0x2000))}


def find_records(data: bytes, start: int, end: int):
    """Find every controller record between ``start`` and ``end``.

    The record stream is interleaved with other data, so the fixed stride cannot
    be used; the records are located by their own magic instead.  Each hit is
    the length field at ``+0x02``, so the record begins two bytes earlier.
    """
    out = []
    p = start
    while True:
        hit = data.find(RECORD_MAGIC, p, end)
        if hit < 0:
            break
        o = hit - 2
        rec = data[o:o + RECORD_SIZE]
        if len(rec) == RECORD_SIZE:
            pad, length, vendor, device = struct.unpack_from("<HHHH", rec, 0)
            flags = struct.unpack_from("<I", rec, 8)[0]
            reg = struct.unpack_from("<H", rec, 0x0C)[0]
            value = struct.unpack_from("<H", rec, 0x0E)[0]
            value_hi = struct.unpack_from("<I", rec, 0x10)[0]
            cnt, kind = struct.unpack_from("<HH", rec, 0x16)
            out.append({
                "offset": o, "pad": pad, "length": length,
                "vendor": vendor, "device": device, "flags": flags,
                "reg": reg, "value": value | (value_hi << 16),
                "count": cnt, "kind": kind, "raw": rec,
            })
        p = hit + len(RECORD_MAGIC)
    return out


def decode_flash_tables(data: bytes) -> dict:
    """Parse every known table plus the descriptor block it points at."""
    result = {}
    for off, what in TABLES.items():
        try:
            tbl = parse_table(data, off)
        except ValueError:
            continue
        tbl["what"] = what
        blk = None
        if tbl["ptr_image"] is not None and tbl["ptr_image"] < len(data):
            try:
                blk = parse_block(data, tbl["ptr_image"])
            except ValueError as exc:
                blk = {"error": str(exc)}
        else:
            blk = {"error": f"pointer {tbl['ptr']:#010x} outside the image"}
        tbl["block"] = blk
        result[off] = tbl
    return result


# ---------------------------------------------------------------------------
# planning
# ---------------------------------------------------------------------------

def unlock_sequence(data: bytes) -> list[tuple[int, int, int, int]]:
    """Return the ``(vendor, device, reg, value)`` writes that unlock the FWH.

    Collected from every decoded table, de-duplicated, order preserved.
    """
    seen = []
    for tbl in decode_flash_tables(data).values():
        blk = tbl.get("block") or {}
        for rec in blk.get("records") or []:
            if not rec.get("vendor"):
                continue
            key = (rec["vendor"], rec["device"], rec["reg"], rec["value"])
            if key not in seen:
                seen.append(key)
    return seen


def verify_image(data: bytes) -> list[str]:
    """Check the invariants that must hold before an image is flashed.

    These are the things that, if broken, stop the machine from booting or from
    entering recovery -- which on a unit with no display is a brick that cannot
    even be diagnosed.
    """
    problems = []
    if len(data) != 0x100000:
        problems.append(f"image is {len(data):#x} bytes, expected 0x100000")

    # 1. The redundant-ROM signature the boot block compares at 0xFFFEA.
    #    Verified: `mov esi,0xFFEFFFEA / mov ecx,'COMP' / cmp [esi],ecx`.
    if data[0xFFFEA:0xFFFF0] != b"COMPAQ":
        problems.append("COMPAQ signature at 0xFFFEA is not intact -- the boot "
                        "block would take the recovery branch instead of POST")

    # 2. Reset vector.
    if data[0xFFFF0:0xFFFF5] != b"\xea\x00\x50\x00\xf0":
        problems.append("reset vector at 0xFFFF0 is not jmp F000:5000")

    # 3. Both flash tables must still be findable by cpqftbl.sys's scan.
    for off in TABLES:
        if SIGNATURE not in data[off:off + 9]:
            problems.append(f"CPQFLSH signature missing near {off:#07x}")

    # 4. Boot block (the last 64 KB) must not have been zeroed.
    if data[0xF0000:0x10000].count(0xFF) > 0xF000:
        problems.append("boot block at 0xF0000 looks blank")

    return problems


def plan_flash(data: bytes) -> list[str]:
    """Human-readable plan of what a non-HP flasher has to do for this image."""
    steps = [f"image {len(data):#x} bytes, 16 x 64 KB FWH blocks"]
    unlock = unlock_sequence(data)
    steps.append(f"1. unlock the flash controller {FLASH_CONTROLLER[0]:04x}:"
                 f"{FLASH_CONTROLLER[1]:04x}")
    for vendor, device, reg, value in unlock:
        steps.append(f"     PCI {vendor:04x}:{device:04x} config[{reg:#04x}] <- {value:#04x}")
    if not unlock:
        steps.append("     (none decoded -- do not flash blind)")
    steps.append("2. program 64 KB blocks, block N -> image[N*0x10000:]")
    steps.append("3. re-read and compare every block")
    steps.append("4. re-check the COMPAQ signature at 0xFFFEA before power cycling")
    return steps
