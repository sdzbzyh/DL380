"""Repack a modified ROMPaq container into the original HP SoftPaq .exe.

The factory ``cp005041.exe`` is a Compaq ``cpqstub`` self-extracting
executable::

    [PE stub 0x00000..0x1F000][ZIP payload][Authenticode certificate]

The ZIP payload holds the eight factory files (``cp005041.xml``,
``cpqftbl.sys``, ``CPQP2901.92F``, ``cpqpsmi.sys``, ``cpqsetup.exe``,
``CPQSFP29.CFG``, ``cqsfbase.dll``, ``readme.txt``), all DEFLATED.
``cpqstub`` extracts them and runs the installer named in the XML
(``CPQSETUP.EXE``).

This tool rebuilds that exact format with one entry replaced -- the
``CPQP2901.92F`` ROMPaq container produced by
``tools/package_ipxe_bios.py``.  Entry order, names, timestamps and
attributes are preserved; every other entry is copied byte-for-byte.

Because the payload changes, the factory Authenticode signature no longer
matches.  The patched stub therefore has its security directory cleared
(no dangling certificate pointer) and a freshly computed PE checksum.
The result is an *unsigned* SoftPaq in the factory format; Windows may
show it as an unknown publisher, which is expected for a locally rebuilt
package.

Scope note: the rebuilt .exe drives the original Windows installer path
(cpqsetup + cpqftbl.sys under NT/2000/2003).  Where that path is
unavailable, flash the same ``CPQP2901.92F`` container through the ROMPAQ
recovery path instead (see ``docs/RECOVERY.md``).
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import io
import struct
import sys
import zipfile
from pathlib import Path

import cpqrom
import flashtbl

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULT_STOCK_EXE = ROOT / "cp005041.exe"
DEFAULT_ENTRY = "CPQP2901.92F"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pe_layout(exe: bytes) -> dict:
    """Locate the PE header fields we need."""
    if len(exe) < 0x40 or exe[:2] != b"MZ":
        raise ValueError("not an MZ executable")
    pe_off = struct.unpack_from("<I", exe, 0x3C)[0]
    if exe[pe_off:pe_off + 4] != b"PE\x00\x00":
        raise ValueError("no PE signature")
    nsec = struct.unpack_from("<H", exe, pe_off + 6)[0]
    opt_size = struct.unpack_from("<H", exe, pe_off + 20)[0]
    opt = pe_off + 24
    magic = struct.unpack_from("<H", exe, opt)[0]
    if magic == 0x10B:      # PE32
        dd_base = opt + 96
    elif magic == 0x20B:    # PE32+
        dd_base = opt + 112
    else:
        raise ValueError(f"unknown optional-header magic {magic:#x}")
    sec_off = opt + opt_size
    raw_end = 0
    for i in range(nsec):
        rsize, rptr = struct.unpack_from("<II", exe, sec_off + i * 40 + 16)
        raw_end = max(raw_end, rptr + rsize)
    return {
        "pe_off": pe_off,
        "opt": opt,
        "checksum_off": opt + 64,
        "security_dir_off": dd_base + 4 * 8,
        "stub_end": raw_end,
    }


def pe_checksum(data: bytes) -> int:
    """Standard PE image checksum (matches the factory file's stored value)."""
    lay = _pe_layout(data)
    skip = lay["checksum_off"]
    total = 0
    n = len(data) & ~1
    for i in range(0, n, 2):
        word = 0 if skip <= i < skip + 4 else struct.unpack_from("<H", data, i)[0]
        total += word
        total = (total & 0xFFFF) + (total >> 16)
    if len(data) & 1:
        total += data[-1]
        total = (total & 0xFFFF) + (total >> 16)
    return (total + len(data)) & 0xFFFFFFFF


def _patched_stub(exe: bytes) -> bytes:
    """Stub with the (now stale) Authenticode directory cleared.

    The checksum is recomputed over the *finished* file by the caller, so
    here we only zero the security directory in a copy of the stub.  The
    checksum field inside this copy is a placeholder until then.
    """
    lay = _pe_layout(exe)
    stub = bytearray(exe[:lay["stub_end"]])
    struct.pack_into("<II", stub, lay["security_dir_off"], 0, 0)
    return bytes(stub)


def validate_container(data: bytes, what: str = "container") -> bytes:
    """Unpack a ROMPaq container and require a flashable 1 MiB image."""
    try:
        img, chunks = cpqrom.unpack(data)
    except Exception as exc:
        raise ValueError(f"{what} is not a readable ROMPaq container: {exc}") from exc
    if len(img) != 0x100000 or len(chunks) != 16:
        raise ValueError(f"{what}: expected 16 x 64 KB chunks, got {len(chunks)}")
    bad = [i for i, c in enumerate(chunks) if not c.crc_ok]
    if bad:
        raise ValueError(f"{what}: chunk CRC mismatch in chunk(s) {bad}")
    problems = flashtbl.verify_image(img)
    if problems:
        raise ValueError(f"{what} fails flash checks: " + "; ".join(problems))
    return img


def build_softpaq(stock_exe: bytes, replacement: bytes, *,
                  entry: str = DEFAULT_ENTRY) -> dict:
    """Return the rebuilt SoftPaq .exe bytes plus a manifest dict."""
    lay = _pe_layout(stock_exe)
    stub_end = lay["stub_end"]
    if stub_end <= 0 or stub_end >= len(stock_exe):
        raise ValueError(f"implausible stub size {stub_end:#x}")

    try:
        zin = zipfile.ZipFile(io.BytesIO(stock_exe))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"stock exe has no readable ZIP payload: {exc}") from exc
    infos = zin.infolist()
    names = [i.filename for i in infos]
    if entry not in names:
        raise ValueError(f"stock exe has no {entry!r} entry (found {names})")
    if names.count(entry) != 1:
        raise ValueError(f"stock exe has duplicate {entry!r} entries")

    stock_flat = validate_container(zin.read(entry), f"stock {entry}")
    new_flat = validate_container(replacement, "replacement container")
    identical = (new_flat == stock_flat)

    payloads = {}
    for info in infos:
        payloads[info.filename] = replacement if info.filename == entry \
            else zin.read(info.filename)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=9) as zout:
        for info in infos:
            ni = copy.copy(info)
            ni.CRC = 0
            ni.compress_size = 0
            ni.file_size = 0
            ni.header_offset = 0
            zout.writestr(ni, payloads[info.filename])

    out = bytearray(_patched_stub(stock_exe) + buf.getvalue())
    struct.pack_into("<I", out, lay["checksum_off"], pe_checksum(bytes(out)))
    result = bytes(out)

    _verify(result, stock_exe, replacement, entry, infos)
    return {
        "exe": result,
        "sha256": _sha256(result),
        "size": len(result),
        "stock_exe_sha256": _sha256(stock_exe),
        "stock_exe_size": len(stock_exe),
        "entry": entry,
        "entry_size": len(replacement),
        "entry_sha256": _sha256(replacement),
        "entry_identical_to_stock": identical,
        "stub_size": stub_end,
        "zip_size": len(result) - stub_end,
        "unsigned": True,
    }


def _verify(new_exe: bytes, stock_exe: bytes, replacement: bytes, entry: str,
            stock_infos) -> None:
    lay = _pe_layout(new_exe)
    if struct.unpack_from("<I", new_exe, lay["checksum_off"])[0] != pe_checksum(new_exe):
        raise ValueError("rebuilt exe PE checksum does not verify")
    sec_va, sec_sz = struct.unpack_from("<II", new_exe, lay["security_dir_off"])
    if (sec_va, sec_sz) != (0, 0):
        raise ValueError("security directory was not cleared")
    try:
        znew = zipfile.ZipFile(io.BytesIO(new_exe))
        zold = zipfile.ZipFile(io.BytesIO(stock_exe))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"rebuilt exe ZIP payload unreadable: {exc}") from exc
    if znew.namelist() != [i.filename for i in stock_infos]:
        raise ValueError("entry order changed during repack")
    for info in znew.infolist():
        want = replacement if info.filename == entry else zold.read(info.filename)
        if znew.read(info.filename) != want:
            raise ValueError(f"entry {info.filename!r} corrupted during repack")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--container", required=True,
                    help="modified ROMPaq container, e.g. build/ipxe-bios-package/CPQP2901.92F.ipxe")
    ap.add_argument("--stock-exe", default=str(DEFAULT_STOCK_EXE),
                    help="factory SoftPaq exe (default: cp005041.exe)")
    ap.add_argument("--entry", default=DEFAULT_ENTRY,
                    help=f"ZIP entry to replace (default: {DEFAULT_ENTRY})")
    ap.add_argument("--out", default="build/cp005041-ipxe.exe",
                    help="output exe (default: build/cp005041-ipxe.exe)")
    ap.add_argument("--force", action="store_true",
                    help="overwrite the output file if it exists")
    args = ap.parse_args(argv)

    out_path = Path(args.out)
    if out_path.exists() and not args.force:
        print(f"error: {out_path} exists; pass --force to overwrite", file=sys.stderr)
        return 2
    try:
        result = build_softpaq(Path(args.stock_exe).read_bytes(),
                               Path(args.container).read_bytes(),
                               entry=args.entry)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(result["exe"])
    print(f"{args.entry}: {result['entry_size']} bytes "
          f"sha256 {result['entry_sha256']}")
    print(f"wrote {out_path}: {result['size']} bytes sha256 {result['sha256']}")
    if result["entry_identical_to_stock"]:
        print("warning: replacement container is identical to stock "
              "(no iPXE placement inside?)", file=sys.stderr)
    print("note: rebuilt SoftPaq is unsigned (factory signature cleared, "
          "PE checksum recomputed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
