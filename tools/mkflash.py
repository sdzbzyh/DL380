"""Build a bootable FreeDOS floppy image that carries a firmware payload.

The DL380 G3 predates UEFI and Windows-based flashing, so the reliable offline
path is a plain 1.44 MB DOS floppy: ``AUTOEXEC.BAT`` runs the vendor flasher
from the very disk the machine booted from.

This script does not ship any HP or FreeDOS binaries.  It **takes** a boot
sector and a kernel (``KERNEL.SYS`` / ``COMMAND.COM``) from a FreeDOS image you
provide, and writes your firmware payload plus a generated ``AUTOEXEC.BAT`` next
to them::

    python3 tools/mkflash.py --freedos freedos.img \
                          --payload build/CPQP2901.92F.cn \
                          --flasher FLASH.BAT \
                          --out build/flash.img

Nothing is written to the payload itself; it is copied verbatim (the flasher is
responsible for integrity).  A ``SHA256.TXT`` is generated next to it so the
operator can verify what actually booted.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fat12

SECTOR = 512
FLOPPY_SIZE = 1440 * 1024


def _boot_signature_ok(blob: bytes) -> bool:
    return len(blob) >= 512 and blob[510:512] == b"\x55\xaa"


def build(freedos_path: str, payloads, flasher: str, out_path: str,
          label: str = "DL380BIOS") -> str:
    base = bytearray(open(freedos_path, "rb").read())
    if len(base) < FLOPPY_SIZE:
        base += b"\x00" * (FLOPPY_SIZE - len(base))
    base = base[:FLOPPY_SIZE]
    if not _boot_signature_ok(base):
        raise SystemExit(f"{freedos_path}: not a bootable floppy image")

    vol = fat12.Volume(base)

    # keep the boot files that make the image bootable, replace everything else
    keep = {"KERNEL", "COMMAND", "FREEDOS"}
    for f in vol.listdir():
        if f["attr"] & fat12.ATTR_DIRECTORY:
            continue
        if (f["name"], f["ext"]) in keep:
            continue
        vol.delete(f["path"])

    vol.write_file("AUTOEXEC.BAT", _autoexec(payloads, flasher).encode("ascii"))

    vol.write_file(_flasher_name(flasher), flasher.encode("ascii"))

    lines = []
    for name, source in payloads:
        blob = open(source, "rb").read()
        vol.write_file(name, blob)
        lines.append(f"{hashlib.sha256(blob).hexdigest()}  {name}")
        print(f"  + {name:14s} {len(blob):>8d} bytes  sha256 {lines[-1][:16]}…")
    vol.write_file("SHA256.TXT", ("\r\n".join(lines) + "\r\n").encode("ascii"))

    free = vol.free_clusters()
    print(f"  volume: {len(vol.listdir())} entries, {len(free) * vol.bps} bytes still free")

    out = vol.to_bytes()
    if len(out) != FLOPPY_SIZE:
        raise SystemExit("internal error: volume changed size")
    open(out_path, "wb").write(out)
    print(f"wrote {out_path} ({len(out)} bytes)")
    return out_path


def _flasher_name(flasher: str) -> str:
    base = os.path.basename(flasher)
    return base.upper()


def _autoexec(payloads, flasher: str) -> str:
    lines = [
        "@ECHO OFF",
        "SET PATH=A:\\;A:\\FREEDOS",
        "PROMPT $P$G",
        "ECHO.",
        "ECHO DL380 G3 firmware flash medium",
        "ECHO ----------------------------------------",
        "VER",
        "ECHO.",
        "ECHO Payload:",
    ]
    for name, _ in payloads:
        lines.append(f"ECHO   {name}")
    lines += [
        "ECHO.",
        "ECHO Verify the checksums before flashing:",
        "ECHO   type SHA256.TXT",
        "ECHO.",
        "PAUSE",
        "",
        f"CALL A:\\{_flasher_name(flasher)}",
        "ECHO.",
        "ECHO Flash routine finished. Remove the medium and power-cycle.",
        "PAUSE",
    ]
    return "\r\n".join(lines) + "\r\n"


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--freedos", required=True, help="bootable FreeDOS 1.44 MB image")
    ap.add_argument("--payload", action="append", nargs=2, required=True,
                    metavar=("NAME", "PATH"),
                    help="file to place in the root, e.g. CPQP2901.92F build/x.cn")
    ap.add_argument("--flasher", required=True,
                    help="flash batch file to run from AUTOEXEC.BAT")
    ap.add_argument("--out", required=True)
    ap.add_argument("--label", default="DL380BIOS")
    args = ap.parse_args(argv[1:])

    print("building flash medium")
    build(args.freedos, args.payload, args.flasher, args.out, args.label)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
