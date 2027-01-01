"""Build a DL380 G3 BIOS package with an iPXE option ROM inserted.

Safety contract
---------------
This tool never overwrites the stock PXE ROM at flash ``0x7A000``.  It:

1. unpacks the stock ROMPaq container and verifies it (chunk CRCs and the
   ``$CPQFLSH`` flash invariants in :mod:`flashtbl`);
2. validates the candidate ROM *strictly* -- ``55AA`` signature, declared
   size, byte checksum, the PCIR pointer in the legacy header, an exact
   ``14E4:16A7`` / Ethernet-class match, and a size that fits the verified
   86 KB hole at ``0x224F8``;
3. places only the ROM's *declared* bytes into that hole and retargets the
   two immediates of the BIOS NIC shadow copy at ``0xDCBE9``;
4. proves the result differs from stock **only** inside the placement slot
   and those two immediates, that the original ROM is byte-identical, and
   that the slot tail is still ``0xFF``;
5. repacks the ROMPaq container and re-unpacks it, requiring a byte-exact
   round trip with all chunk CRCs valid.

The input ROM must be a PCI option ROM (iPXE ``14e416a7.rom``).  An iPXE
``.pxe`` NBP image is deliberately rejected: it has no ``55AA``/PCIR header
and is meant to be chainloaded by an existing PXE stack, not executed as a
BIOS option ROM.

Nothing here flashes hardware.  The tool only writes files; flashing still
uses the recovery paths documented in ``docs/RECOVERY.md``.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import struct
import sys
from pathlib import Path

import cpqrom
import flashtbl
import optrom

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULT_STOCK = ROOT / "cp005041" / "CPQP2901.92F"

EXPECTED_VENDOR = 0x14E4
EXPECTED_DEVICE = 0x16A7
#: PCIR class-code bytes for Ethernet (0x020000).  The stock Intel ROM stores
#: base/sub/programme in that order (02 00 00); iPXE stores the 24-bit class
#: code little-endian (00 00 02).  Both encodings are accepted.
EXPECTED_CLASSES = {b"\x02\x00\x00", b"\x00\x00\x02"}

SLOT = optrom.DEFAULT_SLOT
SLOT_END = optrom.DEFAULT_SLOT_END
SLOT_SIZE = SLOT_END - SLOT
NIC_COPY_LEN_BYTES = 12  # mov esi,imm32 (6) + mov ecx,imm32 (6)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hex_range(start: int, end: int) -> str:
    return f"{start:#x}-{end:#x}"


def inspect_rom(rom: bytes, source: str = "<memory>") -> dict:
    """Strictly validate a candidate replacement ROM.

    :func:`optrom.validate_rom` is intentionally permissive (it also parses
    the stock Intel ROM); packaging for a real flash needs the exact PCI
    identity and a PCIR reachable through the legacy header pointer.
    """
    info = optrom.validate_rom(rom)
    declared = info["size"]
    if declared > SLOT_SIZE:
        raise ValueError(
            f"{source}: ROM declares {declared:#x} bytes but the verified "
            f"free slot at {SLOT:#x} holds only {SLOT_SIZE:#x} bytes")
    if info["pcir"] is None:
        raise ValueError(f"{source}: no usable PCIR structure found")
    header_ptr = struct.unpack_from("<H", rom, 0x18)[0]
    if header_ptr != info["pcir"]:
        raise ValueError(
            f"{source}: legacy header PCIR pointer is {header_ptr:#x}, "
            f"not the validated descriptor at {info['pcir']:#x}")
    if (info["vendor"], info["device"]) != (EXPECTED_VENDOR, EXPECTED_DEVICE):
        raise ValueError(
            f"{source}: PCI {info['vendor']:#06x}:{info['device']:#06x} "
            f"does not match the G3 NIC {EXPECTED_VENDOR:#06x}:"
            f"{EXPECTED_DEVICE:#06x}")
    if info["class"] not in EXPECTED_CLASSES:
        raise ValueError(
            f"{source}: PCIR class {info['class'].hex()} is not Ethernet 0x020000")
    image_length = info.get("image_length")
    if image_length != declared:
        raise ValueError(
            f"{source}: PCIR image length {image_length!r} differs from "
            f"the header size {declared:#x}")
    ds_len = struct.unpack_from("<H", rom, info["pcir"] + 10)[0]
    if ds_len < 0x18:
        raise ValueError(f"{source}: PCIR structure length {ds_len:#x} < 0x18")
    # Code type 0 = legacy x86 real-mode image (all this BIOS can run);
    # indicator bit 7 must be set on the (single) last image, or some
    # BIOSes keep scanning past our ROM for a follow-on image.
    code_type = rom[info["pcir"] + 0x14]
    indicator = rom[info["pcir"] + 0x15]
    if code_type != 0:
        raise ValueError(f"{source}: PCIR code type {code_type:#x} is not "
                         "legacy x86 (0)")
    if not indicator & 0x80:
        raise ValueError(f"{source}: PCIR indicator {indicator:#08x} does "
                         "not mark the last image (bit 7 clear)")

    info = dict(info)
    info.update({
        "source": source,
        "file_size": len(rom),
        "extra_bytes_beyond_declared": len(rom) - declared,
        "sha256": _sha256(rom),
        "inserted_sha256": _sha256(rom[:declared]),
        "header_pcir_ptr": header_ptr,
        "pcir_length": ds_len,
        "pcir_code_type": code_type,
        "pcir_indicator": indicator,
        "checksum_ok": (sum(rom[:declared]) & 0xFF) == 0,
    })
    return info


def _diff_ranges(a: bytes, b: bytes) -> list[tuple[int, int]]:
    """Contiguous ``[start, end)`` ranges where ``a`` and ``b`` differ."""
    ranges: list[tuple[int, int]] = []
    start = None
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            if start is None:
                start = i
        elif start is not None:
            ranges.append((start, i))
            start = None
    if start is not None:
        ranges.append((start, min(len(a), len(b))))
    return ranges


def _allowed(i: int, declared: int) -> bool:
    in_slot = SLOT <= i < SLOT + declared
    in_copy = optrom.NIC_COPY_SITE <= i < optrom.NIC_COPY_SITE + NIC_COPY_LEN_BYTES
    return in_slot or in_copy


def verify_modified(stock: bytes, modified: bytes, rom_info: dict) -> dict:
    """Prove ``modified`` is stock plus *only* the intended iPXE placement."""
    declared = rom_info["size"]
    problems = flashtbl.verify_image(modified)
    if problems:
        raise ValueError("modified image fails flash checks: " + "; ".join(problems))
    if len(modified) != optrom.IMAGE_SIZE:
        raise ValueError(f"modified image is {len(modified):#x} bytes, expected 1 MiB")

    placed = optrom.validate_rom(modified[SLOT:SLOT + declared])
    if (placed["vendor"], placed["device"]) != (EXPECTED_VENDOR, EXPECTED_DEVICE):
        raise ValueError("placed ROM does not validate as 14E4:16A7 after insertion")
    if placed["size"] != declared:
        raise ValueError("placed ROM size changed after insertion")
    if _sha256(modified[SLOT:SLOT + declared]) != rom_info["inserted_sha256"]:
        raise ValueError("placed bytes differ from the validated ROM prefix")
    if any(b != 0xFF for b in modified[SLOT + declared:SLOT_END]):
        raise ValueError("slot tail beyond the ROM is not blank 0xFF")
    if modified[optrom.NIC_ROM_OFFSET:optrom.NIC_ROM_OFFSET + optrom.NIC_ROM_SIZE] != \
            stock[optrom.NIC_ROM_OFFSET:optrom.NIC_ROM_OFFSET + optrom.NIC_ROM_SIZE]:
        raise ValueError("the original PXE ROM at 0x7A000 was modified")

    src_imm = struct.unpack_from("<I", modified, optrom.NIC_COPY_SRC_IMM)[0]
    len_imm = struct.unpack_from("<I", modified, optrom.NIC_COPY_LEN_IMM)[0]
    if src_imm != optrom.FLASH_BASE + SLOT:
        raise ValueError(f"NIC copy source immediate is {src_imm:#010x}")
    if len_imm != declared // 4:
        raise ValueError(f"NIC copy length immediate is {len_imm:#x} dwords")

    ranges = _diff_ranges(stock, modified)
    stray = [(s, e) for s, e in ranges
             if any(not _allowed(i, declared) for i in range(s, e))]
    if stray:
        pretty = ", ".join(_hex_range(s, e) for s, e in stray[:5])
        raise ValueError(f"modified image differs outside the intended areas: {pretty}")
    diff_count = sum(1 for a, b in zip(stock, modified) if a != b)
    return {
        "flashtbl_problems": [],
        "placed_rom": {
            "vendor": f"{placed['vendor']:04x}",
            "device": f"{placed['device']:04x}",
            "size": placed["size"],
            "pcir_offset": placed["pcir"],
        },
        "original_nic_rom_unchanged": True,
        "slot_tail_is_ff": True,
        "nic_copy": {
            "site": optrom.NIC_COPY_SITE,
            "old_bytes": stock[optrom.NIC_COPY_SITE:
                                optrom.NIC_COPY_SITE + NIC_COPY_LEN_BYTES].hex(),
            "new_bytes": modified[optrom.NIC_COPY_SITE:
                                  optrom.NIC_COPY_SITE + NIC_COPY_LEN_BYTES].hex(),
            "source_immediate": f"{src_imm:#010x}",
            "length_dwords": len_imm,
            "length_bytes": len_imm * 4,
        },
        "diff_ranges": [{"start": s, "end": e} for s, e in ranges],
        "diff_byte_count": diff_count,
    }


def build_package(stock_blob: bytes, rom: bytes, *,
                  ipxe_commit: str = "", rom_source: str = "<memory>") -> dict:
    """Return ``flat``/``container`` bytes and a manifest dict (no file I/O)."""
    stock_img, chunks = cpqrom.unpack(stock_blob)
    if len(stock_img) != optrom.IMAGE_SIZE:
        raise ValueError(f"stock image is {len(stock_img):#x} bytes, expected 1 MiB")
    if not all(c.crc_ok for c in chunks):
        raise ValueError("stock container has a bad chunk CRC; refusing to build on it")
    problems = flashtbl.verify_image(stock_img)
    if problems:
        raise ValueError("stock image fails flash checks: " + "; ".join(problems))
    expected_copy = bytes.fromhex("66be00a0f7ff66b900400000")
    if stock_img[optrom.NIC_COPY_SITE:optrom.NIC_COPY_SITE + NIC_COPY_LEN_BYTES] != expected_copy:
        raise ValueError("stock NIC copy immediates are not the expected P29 bytes")
    if any(b != 0xFF for b in stock_img[SLOT:SLOT_END]):
        raise ValueError(f"stock slot {SLOT:#x}-{SLOT_END:#x} is not blank; refusing to place a ROM")
    if (SLOT, SLOT_SIZE) not in optrom.find_slots(stock_img, min_size=0x8000):
        # find_slots reports the *maximal* run; the verified hole may be a
        # prefix-free run starting at SLOT.  The explicit checks above are
        # the safety gate, so only warn-level mismatch is tolerated here by
        # construction: (SLOT, SLOT_SIZE) is the run for the stock P29 image.
        raise ValueError("the verified 86 KB hole was not found in the stock image")

    rom_info = inspect_rom(rom, rom_source)
    declared = rom_info["size"]

    img = bytearray(stock_img)
    optrom.place_rom(img, rom, SLOT)
    optrom.retarget_nic_copy(img, SLOT, declared)
    verification = verify_modified(stock_img, bytes(img), rom_info)

    for i, ch in enumerate(chunks):
        ch.data = bytes(img[i * cpqrom.CHUNK_SIZE:(i + 1) * cpqrom.CHUNK_SIZE])
    container = cpqrom.pack(chunks)
    back_img, back_chunks = cpqrom.unpack(container)
    if back_img != bytes(img):
        raise ValueError("repacked container does not round-trip byte-exactly")
    if not all(c.crc_ok for c in back_chunks):
        raise ValueError("repacked container has a bad chunk CRC")
    verification["container_roundtrip"] = True
    verification["container_chunk_crc_ok"] = True

    manifest = {
        "schema": 1,
        "tool": "tools/package_ipxe_bios.py",
        "generated_at_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(),
        "base": {
            "container_sha256": _sha256(stock_blob),
            "container_size": len(stock_blob),
            "flat_sha256": _sha256(stock_img),
            "flat_size": len(stock_img),
            "description": "stock CPQP2901.92F (P29, 2004-09-15) from cp005041/",
        },
        "ipxe": {
            "commit": ipxe_commit or None,
            "rom": {
                "source": rom_info["source"],
                "sha256": rom_info["sha256"],
                "file_size": rom_info["file_size"],
                "declared_size": declared,
                "inserted_sha256_first_declared_bytes": rom_info["inserted_sha256"],
                "extra_bytes_beyond_declared": rom_info["extra_bytes_beyond_declared"],
                "vendor": f"{rom_info['vendor']:04x}",
                "device": f"{rom_info['device']:04x}",
                "class_code_bytes": rom_info["class"].hex(),
                "pcir_offset": rom_info["pcir"],
                "pcir_length": rom_info["pcir_length"],
                "checksum_ok": rom_info["checksum_ok"],
            },
        },
        "placement": {
            "slot_offset": SLOT,
            "slot_end": SLOT_END,
            "slot_size": SLOT_SIZE,
            "original_nic_rom_offset": optrom.NIC_ROM_OFFSET,
            "original_nic_rom_size": optrom.NIC_ROM_SIZE,
            "original_nic_rom_unchanged": True,
        },
        "verification": verification,
        "outputs_sha256": {
            "modified_container": _sha256(container),
            "modified_flat_image": _sha256(bytes(img)),
        },
        "outputs_size": {
            "modified_container": len(container),
            "modified_flat_image": len(img),
        },
        "rollback": {
            "preferred": "Flash the unmodified stock container kept beside this package (CPQP2901.92F.stock) through the same recovery path.",
            "image_level": "On the flat image: optrom.restore_nic_copy(img) then optrom.restore_slot(img) reproduces stock byte-for-byte.",
        },
    }
    return {"flat": bytes(img), "container": container, "manifest": manifest,
            "rom_info": rom_info}


def _readme_text(manifest: dict) -> str:
    rom = manifest["ipxe"]["rom"]
    ver = manifest["verification"]
    return f"""DL380 G3 iPXE BIOS package (EXPERIMENTAL - second/test machine only)

This package inserts a PCI option ROM (not an iPXE .pxe NBP image) into the
verified free hole at flash {SLOT:#x} and retargets the BIOS NIC shadow copy
at {optrom.NIC_COPY_SITE:#x}. The stock PXE ROM at {optrom.NIC_ROM_OFFSET:#x} is untouched.

ROM:      {rom['vendor']}:{rom['device']} class {rom['class_code_bytes']} declared {rom['declared_size']} bytes sha256 {rom['sha256']}
iPXE git: {manifest['ipxe']['commit']}
Modified container sha256: {manifest['outputs_sha256']['modified_container']}
Modified container size:   {manifest['outputs_size']['modified_container']} bytes
Changed bytes vs stock:    {ver['diff_byte_count']}

Safety gates before flashing anything:
 1. First chainload/boot the same iPXE build WITHOUT flashing (existing PXE
    -> iPXE .pxe, or iLO virtual media) and prove DHCP/HTTP/script work on
    the BCM5703X (14e4:16a7) ports. A ROM that has never run must not be
    the first thing written to flash.
 2. Back up / read back the machine's current BIOS and keep the stock
    container in this directory (CPQP2901.92F.stock) as the rollback image.
 3. Flash only through a monitored path (iLO virtual floppy / ROMPAQ
    recovery or an offline programmer), with power uninterrupted, and do
    not power-cycle until completion is reported.
 4. After reboot, confirm the iPXE banner/ROM117 size, DHCP, and one HTTP
    boot. If it hangs before POST completes, restore the stock container.

Rollback (image level): restore_nic_copy() + restore_slot() on the flat
image reproduces stock byte-for-byte (verified by the test suite).
"""


def write_package(outdir: Path, stock_blob: bytes, rom: bytes, *,
                  ipxe_commit: str = "", rom_source: str = "", force: bool = False) -> dict:
    result = build_package(stock_blob, rom, ipxe_commit=ipxe_commit,
                           rom_source=rom_source or "<input>")
    manifest = result["manifest"]
    outdir.mkdir(parents=True, exist_ok=True)
    if any(outdir.iterdir()) and not force:
        raise ValueError(f"{outdir} is not empty; pass --force to overwrite package files")

    files = {
        "CPQP2901.92F.ipxe": result["container"],
        "ipxe-bios.bin": result["flat"],
        "ipxe-14e4-16a7.rom": rom,
        "CPQP2901.92F.stock": stock_blob,
    }
    for name, data in files.items():
        (outdir / name).write_bytes(data)
    manifest["outputs_sha256"].update({
        "input_rom_file": _sha256(rom),
        "stock_container_copy": _sha256(stock_blob),
    })
    (outdir / "README.txt").write_text(_readme_text(manifest), encoding="utf-8")
    (outdir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    sums = []
    for path in sorted(p for p in outdir.iterdir() if p.is_file()):
        sums.append(f"{_sha256(path.read_bytes())}  {path.name}")
    (outdir / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")
    return manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rom", required=True, help="iPXE PCI ROM, e.g. bin-x86_64-pcbios/14e416a7.rom")
    ap.add_argument("--stock", default=str(DEFAULT_STOCK),
                    help="stock ROMPaq container (default: cp005041/CPQP2901.92F)")
    ap.add_argument("--outdir", default="build/ipxe-bios-package",
                    help="output directory (default: build/ipxe-bios-package)")
    ap.add_argument("--ipxe-commit", default="", help="record the iPXE git commit in the manifest")
    ap.add_argument("--force", action="store_true",
                    help="overwrite package files if the output directory is not empty")
    args = ap.parse_args(argv)

    stock_path = Path(args.stock)
    rom_path = Path(args.rom)
    try:
        manifest = write_package(
            Path(args.outdir), stock_path.read_bytes(), rom_path.read_bytes(),
            ipxe_commit=args.ipxe_commit, rom_source=str(rom_path), force=args.force)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    rom = manifest["ipxe"]["rom"]
    print(f"ROM {rom['vendor']}:{rom['device']} declared {rom['declared_size']} bytes "
          f"-> slot {SLOT:#x}")
    print(f"modified container sha256 {manifest['outputs_sha256']['modified_container']}")
    print(f"wrote package to {args.outdir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
