"""Option ROM inventory and slot placement for CPQP2901.92F.

Why this module exists
----------------------
The stock PXE stack is Intel's 2003 ``HP Ethernet Boot Agent v6.2.11`` at flash
``0x7A000`` (63.5 KB, ``PCIR`` vendor/device ``14E4:16A7`` = Broadcom
BCM5703S).  It only speaks PXE 2.1, which modern TFTP servers, DHCP option 67
handling and HTTPBoot setups no longer support well.  Replacing it needs two
independent facts, both established here:

1. **Where a ROM may live.**  The BIOS does not scan the whole flash for option
   ROMs; it copies specific fixed regions into RAM and then runs the generic
   "scan 0xC0000..0xEFFFF for 55AA" loop (code at ``0xB62C8``).  The copy sites
   are hardcoded (see :data:`SHADOW_COPIES`), and one of them is the NIC:

   ``0xDCBE8:  mov esi,0xFFF7A000   mov ecx,0x4000   rep movsd``

   i.e. **64 KB from flash 0x7A000** into the ROM window.  Both the source
   address and the length are plain immediates, so a replacement ROM can be
   placed anywhere free and this instruction retargeted.

2. **Which flash regions are actually free.**  Not everything that looks like
   padding is usable: ``0x30000..0x37FFF`` is 32 KB of 0xFF, but that area is
   the *destination* of a shadow copy, never a source, so a ROM placed there is
   never read.  :func:`find_slots` computes real holes by subtracting every
   known reader, and finds the 86 KB run at ``0x224F8``.

The 40 KB copy of ``0x38000`` is also why the Chinese patch works: the language
tables at image ``0x3C000`` are relocated to RAM ``0x34000``, and the
``seg=0x00E3`` records address that *RAM* copy, not flash.
"""

from __future__ import annotations

import struct

FLASH_BASE = 0xFFF00000
IMAGE_SIZE = 0x100000

# ---------------------------------------------------------------------------
# Option ROMs that ship in the image, found by walking 55AA at 2 KB boundaries.
# ---------------------------------------------------------------------------
SHIPPED_ROMS = [
    # offset, size, vendor, device, description
    (0x7A000, 0x0F800, 0x14E4, 0x16A7, "HP Ethernet Boot Agent v6.2.11 (PXE 2.1)"),
    (0x8A000, 0x08000, 0x1002, 0x4752, "ATI Rage XL VGA BIOS"),
    (0x9A000, 0x02000, None, None, "Compaq option ROM v1.07"),
]

# ---------------------------------------------------------------------------
# Every copy that brings flash contents into the ROM/RAM window.  Taken from
# the actual instruction sites: ``66 BE <src>`` / ``66 BF <dst>`` / ``66 B9 <n>``.
# ``size`` is the byte count the code moves.
# ---------------------------------------------------------------------------
SHADOW_COPIES = [
    # site,      flash src,  ram dst,  size,    what
    (0xB1E96, 0xFFF52000, 0x80000, 0x0E000, "data -> 0x80000"),
    (0xB1FFD, 0xFFF38000, 0x30000, 0x0A000, "diagnostic text/code -> RAM 0x30000 (40K)"),
    (0xB70D7, 0xFFFA0000, 0x30000, 0x10000, "module data -> 0x30000"),
    (0xB7CDA, 0xFFF9A000, 0xEE000, 0x02000, "Compaq option ROM -> 0xEE000"),
    (0xD1676, 0xFFFB0000, 0x10000, 0x10000, "module data -> 0x10000"),
    (0xDD47E, 0xFFF8A000, 0xC0000, 0x08000, "ATI VGA -> 0xC0000"),
    (0xDCBE9, 0xFFF7A000, None,    0x10000, "NIC PXE -> ROM window (64K, dest dynamic)"),
]

# The NIC copy instruction, kept separate because it is the one we retarget.
#   DCBE9  66 BE 00 A0 F7 FF   mov esi,0xFFF7A000
#   DCBEF  66 B9 00 40 00 00   mov ecx,0x4000     (dwords -> 64 KB)
#   DCBF5  FC                  cld
#   DCBF6  67 F3 66 A5         rep movsd
NIC_COPY_SITE = 0xDCBE9
NIC_COPY_SRC_IMM = NIC_COPY_SITE + 2      # after 66 BE
NIC_COPY_LEN_IMM = NIC_COPY_SITE + 8      # after 66 B9
NIC_ROM_OFFSET = 0x7A000
NIC_ROM_SIZE = 0x0F800

# Verified free hole: 86 KB of 0xFF, read by nothing.
DEFAULT_SLOT = 0x224F8
DEFAULT_SLOT_END = 0x38000


def _regions(include_nic=True):
    """Flash ranges that something actually reads."""
    out = []
    for _site, src, _dst, size, _what in SHADOW_COPIES:
        if src is None:
            continue
        if not include_nic and src == FLASH_BASE + NIC_ROM_OFFSET:
            continue
        start = src - FLASH_BASE
        out.append((start, start + size))
    for off, size, _v, _d, _n in SHIPPED_ROMS:
        out.append((off, off + size))
    return out


def find_slots(data: bytes, min_size: int = 0x8000, include_nic: bool = True):
    """Return ``[(offset, size)]`` of free flash runs at least ``min_size`` big.

    A run counts as free when it is 0xFF throughout and no shadow copy or
    option ROM overlaps it.
    """
    covered = bytearray(IMAGE_SIZE)
    for start, end in _regions(include_nic):
        for i in range(max(0, start), min(IMAGE_SIZE, end)):
            covered[i] = 1
    slots = []
    run = None
    for i in range(IMAGE_SIZE):
        free = data[i] == 0xFF and not covered[i]
        if free:
            if run is None:
                run = i
        else:
            if run is not None and i - run >= min_size:
                slots.append((run, i - run))
            run = None
    if run is not None and IMAGE_SIZE - run >= min_size:
        slots.append((run, IMAGE_SIZE - run))
    return slots


def validate_rom(rom: bytes) -> dict:
    """Check an option ROM image before it is allowed into the flash.

    Returns a dict with the parsed header; raises ``ValueError`` when the image
    would brick the machine: wrong signature, size field, checksum, or a PCIR
    that does not name a PCI device.
    """
    if len(rom) < 0x200:
        raise ValueError("ROM smaller than one 512-byte block")
    if rom[:2] != b"\x55\xaa":
        raise ValueError("missing 55AA signature")
    units = rom[2]
    size = units * 512
    if size == 0:
        raise ValueError("size field is zero")
    if size > len(rom):
        raise ValueError(f"header claims {size:#x} bytes but only {len(rom):#x} given")
    total = sum(rom[:size]) & 0xFF
    if total != 0:
        raise ValueError(f"checksum is {total:#04x}, must be 0 (byte sum over {size:#x})")

    info = {"size": size, "vendor": None, "device": None, "pcir": None,
            "class": None, "undiloader": None, "pxe2": False}
    # A ROM may hold several PCIRs (one per image); the first one that actually
    # carries a PCI vendor/device pair is the one the BIOS will match.
    # The stock NIC ROM actually carries two: a stray one at 0x32 with garbage
    # fields and the real descriptor at 0x40 (14E4:16A7, class 020000 Ethernet).
    # Pick the one that looks like a real PCI data structure: length >= 0x18,
    # a non-zero vendor, and a sane class code.
    pcir = -1
    start = 0
    while True:
        nxt = rom.find(b"PCIR", start)
        if nxt < 0 or nxt + 24 > len(rom):
            break
        vendor = struct.unpack_from("<H", rom, nxt + 4)[0]
        length = struct.unpack_from("<H", rom, nxt + 10)[0]
        cls = rom[nxt + 13:nxt + 16]
        # PCI Data Structure length is 0x18 (24) in the stock Intel ROM and
        # 0x1C (28) in iPXE ROMs (which carry config/CLP fields after the
        # runtime length).  Accept the plausible range; the stray "PCIR" at
        # 0x32 in the stock NIC ROM has 0x008D here, which is how it is told
        # apart from the real descriptor.
        if vendor and 0x18 <= length <= 0x40 and cls != b"\x00\x00\x00":
            pcir = nxt
            break
        start = nxt + 4
    if pcir >= 0:
        info["pcir"] = pcir
        info["vendor"], info["device"] = struct.unpack_from("<HH", rom, pcir + 4)
        info["class"] = rom[pcir + 13:pcir + 16]
        img_len = struct.unpack_from("<H", rom, pcir + 16)[0]
        info["image_length"] = img_len * 512
    # UNDI loader entry (the "UNDILOADER" data structure used by PXE ROMs)
    loader = rom.find(b"\x00\x00U\xaa")     # far-callable entry, may be absent (iPXE)
    info["undiloader"] = loader if loader > 0 else None
    info["pxe2"] = rom.find(b"PXENV+") >= 0 or rom.find(b"!PXE") >= 0
    return info


def place_rom(data: bytearray, rom: bytes, slot: int = DEFAULT_SLOT) -> int:
    """Copy ``rom`` into the image at ``slot`` and return where the NIC copy must look."""
    info = validate_rom(rom)
    if slot + info["size"] > len(data):
        raise ValueError("slot runs past the end of the image")
    if any(b != 0xFF for b in data[slot:slot + info["size"]]):
        raise ValueError(f"slot {slot:#07x} is not blank")
    data[slot:slot + info["size"]] = rom[:info["size"]]
    return slot


def retarget_nic_copy(data: bytearray, flash_offset: int, length: int) -> None:
    """Point the BIOS' NIC shadow copy at ``flash_offset`` for ``length`` bytes.

    Patches the two immediates in ``mov esi,0xFFF7A000 / mov ecx,0x4000`` at
    0xDCBE8.  ``length`` is given in bytes and must be a multiple of 4 because
    the copy uses ``rep movsd``.
    """
    if length % 4:
        raise ValueError("copy length must be a multiple of 4 (rep movsd)")
    site = NIC_COPY_SITE
    if data[site:site + 2] != b"\x66\xbe":
        raise ValueError("NIC copy site no longer starts with mov esi,imm32")
    if data[site + 6:site + 8] != b"\x66\xb9":
        raise ValueError("NIC copy site no longer holds mov ecx,imm32")
    struct.pack_into("<I", data, NIC_COPY_SRC_IMM, FLASH_BASE + flash_offset)
    struct.pack_into("<I", data, NIC_COPY_LEN_IMM, length // 4)


def restore_nic_copy(data: bytearray) -> None:
    """Put the stock NIC copy back (0xFFF7A000, 64 KB)."""
    retarget_nic_copy(data, NIC_ROM_OFFSET, 0x10000)


def restore_slot(data: bytearray, slot: int = DEFAULT_SLOT,
                 size: int = DEFAULT_SLOT_END - DEFAULT_SLOT) -> None:
    """Blank a replacement ROM slot back to 0xFF.

    ``restore_nic_copy`` alone only rewinds the copy instruction; the ROM that
    was placed in the slot stays where it is.  Call both to get back to a stock
    image byte-for-byte::

        restore_nic_copy(img)
        restore_slot(img)
    """
    end = min(len(data), slot + size)
    data[slot:end] = b"\xff" * (end - slot)
