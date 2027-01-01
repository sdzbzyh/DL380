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
Like the factory writer, ZIP offsets are stored file-absolute (the
stub's own unzipper seeks to them verbatim; ZIP-relative offsets make
it abort with "A package definition file was not found.  The file is
not a valid Package.").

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

``--relax-os`` additionally lifts the installer's built-in OS version
gates (two short conditional jumps in ``cpqsetup.exe`` and one in
``cqsfbase.dll``; see :data:`OS_PATCHES`) and adds NT 6.0/6.1 rows to the
SoftPaq XML, so a stock Windows XP client (5.1, already listed in the
XML prerequisites but rejected by the hard binary gates) and Vista/7
x86 are also accepted.  The bundled kernel drivers remain 32-bit
NT5-era drivers; see ``docs/PXE.md`` for the evidence and limits.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import io
import re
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
DEFAULT_XML_ENTRY = "cp005041.xml"

# Operating-system rows used by the relaxed XML (see relax_xml()).
# Top-level display-list keys are HP-internal catalogue IDs; the two rows
# below are taken verbatim (key + label, NT 6.0) from cp023366.xml /
# cp024810.xml in this repository -- no Vista/7 key is attested anywhere
# in the repo, so none is invented.  Client acceptance instead comes
# from the <prerequisites> version rows (platform/major/minor tuples,
# which need no key) plus the binary gate patches in OS_PATCHES.
RELAX_OS_ROWS = [
    ("1134", "Microsoft Windows Server 2008 W32"),
    ("1136", "Microsoft Windows Server 2008 x64"),
]
PREREQ_ROWS = [(6, 1, "nt"), (6, 1, "nt_x86-64"),
               (6, 0, "nt"), (6, 0, "nt_x86-64")]

# Binary OS-gate patches for --relax-os.  Each entry pins the exact stock
# bytes of one conditional jump; replacing 0x7x with 0xEB turns it into an
# unconditional jump of the same length.  The offsets are file offsets
# inside the named ZIP entry; a stock binary that does not match the
# expected bytes makes the tool fail loudly instead of corrupting it.
# See docs/PXE.md for the disassembly evidence.
OS_PATCHES = {
    "cpqsetup.exe": [
        # file 0x7257 (VA 0x407257): jb 0x407261 -> jmp 0x407261
        (0x7257, bytes.fromhex("7208"), bytes.fromhex("eb08"),
         "accept Windows >= 5 when platform==NT (0x407257 jb -> jmp)"),
        # file 0xd051 (VA 0x40d04a..0x40d051): jne 0x40d058 -> jmp 0x40d058
        (0xD051, bytes.fromhex("7505"), bytes.fromhex("eb05"),
         "accept platform==NT helper (0x40d051 jne -> jmp)"),
    ],
    "cqsfbase.dll": [
        # file 0x57d0 (VA 0x100057d0): jae -> jmp (always report NT >= 5)
        (0x57D0, bytes.fromhex("7302"), bytes.fromhex("eb02"),
         "flash DLL always reports NT>=5 (0x100057d0 jae -> jmp)"),
    ],
}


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


_OS_LIST_START = re.compile(r"<operating_systems>")
_OS_LIST_END = re.compile(r"</operating_systems>")
_OS_KEY_ATTR_RE = re.compile(r'<operating_system\s+key="(\d+)"')
_SUP_ROW_RE = re.compile(r"<supported_operating_system\s[^>]*/>")
_ATTR_RE = re.compile(r'(\w[\w-]*)\s*=\s*"([^"]*)"')


def _newline_of(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _relax_os_list(text: str) -> str:
    """Add the attested NT 6.0 rows to the top-level <operating_systems>.

    Stock style (see cp005041.xml lines 11-21)::

        <operating_system key="69">
          <operating_system_xlate>Microsoft Windows Server 2003</operating_system_xlate>
        </operating_system>

    Idempotent: if both keys are already present the text is returned
    unchanged.
    """
    m_start = _OS_LIST_START.search(text)
    m_end = _OS_LIST_END.search(text, m_start.end() if m_start else 0)
    if not (m_start and m_end):
        raise ValueError("xml: operating_systems block not found")
    block = text[m_start.end():m_end.start()]
    existing = set(_OS_KEY_ATTR_RE.findall(block))
    if all(k in existing for k, _n in RELAX_OS_ROWS):
        return text
    nl = _newline_of(text)
    add = "".join(
        f'    <operating_system key="{key}">{nl}'
        f'      <operating_system_xlate>{name}</operating_system_xlate>{nl}'
        f'    </operating_system>{nl}'
        for key, name in RELAX_OS_ROWS if key not in existing)
    # Insert just before the closing tag, i.e. after the last stock entry
    # (block ends with the newline+indent preceding </operating_systems>;
    # backtrack over that indent so the new entries align with the stock).
    pos = m_end.start()
    while pos > 0 and text[pos - 1] in " \t":
        pos -= 1
    return text[:pos] + add + text[pos:]


def _relax_prerequisites(text: str) -> str:
    """Add NT 6.0/6.1 supported_operating_system rows (idempotent).

    Stock rows look like::

        <supported_operating_system platform="nt" major="5" minor="1" sr="OEM" />

    The 5.1 (XP) row is already there; we append 6.1/6.0 for both nt
    and nt_x86-64, matching the stock attribute order and spacing.
    """
    m_start = re.search(r"<prerequisites>", text)
    m_end = re.search(r"</prerequisites>", text)
    if not (m_start and m_end):
        raise ValueError("xml: prerequisites block not found")
    block = text[m_start.end():m_end.start()]

    have = set()
    for row in _SUP_ROW_RE.finditer(block):
        attrs = dict(_ATTR_RE.findall(row.group(0)))
        try:
            have.add((int(attrs["major"]), int(attrs["minor"]),
                      attrs.get("platform", "")))
        except (KeyError, ValueError):
            continue
    missing = [r for r in PREREQ_ROWS if r not in have]
    if not missing:
        return text

    rows = list(_SUP_ROW_RE.finditer(block))
    if not rows:
        raise ValueError("xml: no supported_operating_system rows in "
                         "prerequisites")
    nl = _newline_of(text)
    lines = "".join(
        f'      <supported_operating_system platform="{plat}" '
        f'major="{maj}" minor="{min_}" sr="OEM" />{nl}'
        for maj, min_, plat in missing)
    ins_at = m_start.end() + rows[-1].end()
    # rows[-1].end() is followed by the stock newline; put our lines after
    # that newline is wrong (we would strand it), so insert before it and
    # let each added line carry its own terminator.
    return text[:ins_at] + nl + lines.rstrip("\r\n") + text[ins_at:]


def relax_xml(xml_bytes: bytes) -> bytes:
    """Relax the SoftPaq XML: add NT 6.0/6.1 rows; encode as UTF-8.

    Stock cp005041.xml is UTF-8 with a BOM (EF BB BF) and CRLF line
    endings.  The rewrite preserves the BOM and the CRLF style: text is
    edited with ``splitlines()``-friendly handling and re-encoded UTF-8,
    then a BOM is prepended if the stock file had one.  Idempotent: a
    second call returns the input unchanged.
    """
    bom = xml_bytes.startswith(b"\xef\xbb\xbf")
    body = xml_bytes[3:] if bom else xml_bytes
    text = body.decode("utf-8")
    text = _relax_os_list(text)
    text = _relax_prerequisites(text)
    out = text.encode("utf-8")
    return (b"\xef\xbb\xbf" + out) if bom else out


def patch_os_gates(name: str, data: bytes) -> bytes:
    """Apply the OS_PATCHES rows for one ZIP entry; fail if bytes differ."""
    rows = OS_PATCHES.get(name)
    if not rows:
        return data
    buf = bytearray(data)
    for off, want, repl, _why in rows:
        got = bytes(buf[off:off + len(want)])
        if got != want:
            raise ValueError(
                f"{name}: expected stock bytes {want.hex()} at {off:#x}, "
                f"found {got.hex()}; refusing to patch an unknown binary")
        buf[off:off + len(repl)] = repl
    return bytes(buf)


def _zip_central_offsets(zip_bytes: bytes):
    """Yield (central_dir_pos, header_offset) plus EOCD facts for a ZIP.

    Returns (eocd_pos, cd_size, cd_off, [(pos, header_offset), ...]).
    Offsets are whatever is stored in the file (relative or absolute);
    callers decide.  Raises ValueError on structural surprises.
    """
    eocd = zip_bytes.rfind(b"PK\x05\x06")
    if eocd < 0:
        raise ValueError("ZIP: end-of-central-directory not found")
    if eocd + 22 > len(zip_bytes):
        raise ValueError("ZIP: truncated end-of-central-directory")
    (disk, cd_disk, n_disk, n_total, cd_size, cd_off,
     comment_len) = struct.unpack_from("<HHHHIIH", zip_bytes, eocd + 4)
    if disk or cd_disk or n_disk != n_total:
        raise ValueError("ZIP: multi-disk archives are not supported")
    if eocd + 22 + comment_len != len(zip_bytes):
        raise ValueError("ZIP: unexpected trailing bytes after EOCD")
    entries = []
    pos = cd_off
    end = cd_off + cd_size
    if end > len(zip_bytes):
        raise ValueError("ZIP: central directory runs past end of file")
    while pos < end:
        if zip_bytes[pos:pos + 4] != b"PK\x01\x02":
            raise ValueError(f"ZIP: bad central signature at {pos:#x}")
        nlen, xlen, clen = struct.unpack_from("<HHH", zip_bytes, pos + 28)
        hoff = struct.unpack_from("<I", zip_bytes, pos + 42)[0]
        entries.append((pos, hoff))
        pos += 46 + nlen + xlen + clen
    if pos != end:
        raise ValueError("ZIP: central directory size mismatch")
    if len(entries) != n_total:
        raise ValueError("ZIP: entry count mismatch")
    return eocd, cd_size, cd_off, entries


def _absolutize_zip_offsets(zip_bytes: bytes, stub_len: int) -> bytes:
    """Shift ZIP offsets by ``stub_len`` so they are file-absolute.

    The factory SoftPaq writer stores *absolute* offsets (including the
    cpqstub size): in stock ``cp005041.exe`` the first entry's local
    header offset is ``0x1F000``, not 0, and the EOCD central-directory
    offset likewise counts from byte 0 of the .exe.  Python's zipfile
    silently compensates for either convention when reading, but the
    2004-era cpqstub unzipper inside the stub seeks to the stored
    values verbatim -- with ZIP-relative offsets it lands in the middle
    of compressed data, finds no entries, and the stub aborts with
    "A package definition file was not found.  The file is not a valid
    Package."  Rewriting the offsets to the factory convention makes
    the rebuilt file readable by the original stub (and still by
    zipfile, which then sees a zero concat adjustment).
    """
    _eocd, _cd_size, _cd_off, entries = _zip_central_offsets(zip_bytes)
    out = bytearray(zip_bytes)
    for pos, hoff in entries:
        struct.pack_into("<I", out, pos + 42, hoff + stub_len)
    eocd, _s, cd_off, _e = _zip_central_offsets(bytes(out))
    struct.pack_into("<I", out, eocd + 16, cd_off + stub_len)
    return bytes(out)


def _check_absolute_offsets(exe: bytes, stub_len: int) -> None:
    """Require factory-style absolute ZIP offsets in the finished .exe."""
    eocd, cd_size, cd_off, entries = _zip_central_offsets(exe)
    if cd_off != stub_len + (eocd - cd_size - stub_len):
        raise ValueError("central directory offset is not file-absolute")
    for _pos, hoff in entries:
        if hoff < stub_len or exe[hoff:hoff + 4] != b"PK\x03\x04":
            raise ValueError(
                f"entry local-header offset {hoff:#x} is not file-absolute")


def build_softpaq(stock_exe: bytes, replacement: bytes, *,
                  entry: str = DEFAULT_ENTRY,
                  xml_entry: str = DEFAULT_XML_ENTRY,
                  relax_os: bool = False) -> dict:
    """Return the rebuilt SoftPaq .exe bytes plus a manifest dict.

    With ``relax_os=True`` the built-in installer's hard OS gates are
    lifted (see :data:`OS_PATCHES`), the XML is relaxed with NT 6.0/6.1
    rows, and the resulting file differs from stock in a few additional,
    audited places (still every ZIP entry other than the ROM, the XML
    and the two patched binaries is byte-identical to stock).
    """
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

    os_patched = []
    xml_changed = False
    payloads = {}
    for info in infos:
        raw = zin.read(info.filename)
        if info.filename == entry:
            payloads[info.filename] = replacement
        elif relax_os and info.filename == xml_entry:
            new_xml = relax_xml(raw)
            xml_changed = (new_xml != raw)
            payloads[info.filename] = new_xml
        elif relax_os and info.filename in OS_PATCHES:
            new_raw = patch_os_gates(info.filename, raw)
            if new_raw != raw:
                os_patched.append(info.filename)
            payloads[info.filename] = new_raw
        else:
            payloads[info.filename] = raw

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

    zip_bytes = _absolutize_zip_offsets(buf.getvalue(), stub_end)
    out = bytearray(_patched_stub(stock_exe) + zip_bytes)
    struct.pack_into("<I", out, lay["checksum_off"], pe_checksum(bytes(out)))
    result = bytes(out)

    manifest_extra = _verify(result, stock_exe, replacement, entry, infos,
                             relax_os=relax_os, xml_entry=xml_entry)
    manifest = {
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
        "relax_os": bool(relax_os),
    }
    manifest.update(manifest_extra or {})
    return manifest


def _expected_entry_bytes(stock_raw: bytes, name: str, replacement: bytes,
                          entry: str, xml_entry: str, relax_os: bool) -> bytes:
    if name == entry:
        return replacement
    if relax_os and name == xml_entry:
        return relax_xml(stock_raw)
    if relax_os and name in OS_PATCHES:
        return patch_os_gates(name, stock_raw)
    return stock_raw


def _verify(new_exe: bytes, stock_exe: bytes, replacement: bytes, entry: str,
            stock_infos, *, relax_os: bool = False,
            xml_entry: str = DEFAULT_XML_ENTRY) -> dict:
    lay = _pe_layout(new_exe)
    if struct.unpack_from("<I", new_exe, lay["checksum_off"])[0] != pe_checksum(new_exe):
        raise ValueError("rebuilt exe PE checksum does not verify")
    sec_va, sec_sz = struct.unpack_from("<II", new_exe, lay["security_dir_off"])
    if (sec_va, sec_sz) != (0, 0):
        raise ValueError("security directory was not cleared")
    # Factory ZIP offsets are file-absolute; Python's zipfile would
    # tolerate relative ones, but cpqstub's own unzipper would not.
    _check_absolute_offsets(new_exe, lay["stub_end"])
    try:
        znew = zipfile.ZipFile(io.BytesIO(new_exe))
        zold = zipfile.ZipFile(io.BytesIO(stock_exe))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"rebuilt exe ZIP payload unreadable: {exc}") from exc
    if znew.namelist() != [i.filename for i in stock_infos]:
        raise ValueError("entry order changed during repack")

    patched_entries = []
    xml_changed = False
    for info in znew.infolist():
        stock_raw = zold.read(info.filename)
        want = _expected_entry_bytes(stock_raw, info.filename, replacement,
                                     entry, xml_entry, relax_os)
        got = znew.read(info.filename)
        if got != want:
            raise ValueError(f"entry {info.filename!r} corrupted during repack")
        if info.filename in OS_PATCHES and relax_os and got != stock_raw:
            patched_entries.append(info.filename)
        if relax_os and info.filename == xml_entry:
            xml_changed = (got != stock_raw)
    return {
        "os_patched_entries": patched_entries,
        "xml_changed": bool(relax_os and xml_changed),
    }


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
    ap.add_argument("--relax-os", action="store_true",
                    help="lift the installer's hard OS version gates and add "
                         "NT 6.0/6.1 rows to the SoftPaq XML (Windows XP "
                         "client / Vista / 7 x86 also accepted)")
    ap.add_argument("--xml-entry", default=DEFAULT_XML_ENTRY,
                    help=f"XML entry to relax (default: {DEFAULT_XML_ENTRY})")
    args = ap.parse_args(argv)

    out_path = Path(args.out)
    if out_path.exists() and not args.force:
        print(f"error: {out_path} exists; pass --force to overwrite", file=sys.stderr)
        return 2
    try:
        result = build_softpaq(Path(args.stock_exe).read_bytes(),
                               Path(args.container).read_bytes(),
                               entry=args.entry, xml_entry=args.xml_entry,
                               relax_os=args.relax_os)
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
    if result.get("relax_os"):
        print(f"relax-os: xml_changed={result.get('xml_changed')} "
              f"patched={result.get('os_patched_entries')}")
    print("note: rebuilt SoftPaq is unsigned (factory signature cleared, "
          "PE checksum recomputed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
