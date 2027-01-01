#!/usr/bin/env python3
"""Analyse HP SoftPaq CP024810 (Broadcom NC-Series NIC firmware) without Windows.

Why this exists
---------------
CP024810 is the last HP "online firmware upgrade" package that still contains
images for the DL380 G3's onboard NIC.  Running it the intended way needs
Windows Server 2003/2008, the Broadcom management driver, and three chained
updaters (``NicFWUpg.dll`` -> ``NicFWUpg.exe`` -> ``WinFWUpg.exe`` over BMAPI).
None of that is available -- or desirable -- on this machine any more.

This tool answers the questions that have to be settled *before* anyone
thinks about flashing a NIC:

* ``verify``    -- is the extracted directory byte-identical to the ZIP
                   overlay inside ``cp024810.exe``?  Do all ``*.config``
                   references resolve?  Do the ROM checksums, the Broadcom
                   boot-code headers and the ASF/IPMI containers parse?
* ``match``     -- for a PCI VEN/DEV/SUBVEN/SUBDEV (default: the DL380 G3
                   onboard NC7781, ``14E4:16A7`` subsystem ``0E11:00CB``),
                   which firmware files does this package actually select?
                   The answer is cross-checked from four independent sources
                   that must agree: ``cp024810.xml``, the ``*.config`` files,
                   the device tables embedded in ``NicFWUpg.dll``, and the
                   PCI IDs stored *inside* each boot-code image.
* ``extract``   -- copy just the matched files out, with a ``plan.json``.
* ``inventory`` -- classify every firmware file in ``NIC_FW/`` by format.
* ``tables``    -- dump the device tables decoded from ``NicFWUpg.dll``.

Headline finding (see docs/NIC-CP024810.md): the G3 onboard NIC maps to
``NC7781_v2.43.bin`` (boot code 2.43) + ``IPMI_v2.36.bin`` (ASF/IPMI) -- and
**no PXE image at all**.  On a DL380 G3, PXE comes from the Intel Boot Agent
ROM in the *system BIOS* at flash ``0x7A000``, not from NIC NVRAM, so there
is nothing in this package that modernises PXE.  Do not flash the
``PXE_SR_v3.2.2.bin`` image (that is for the BCM5701-based NC6770/NC7770)
into a G3 NIC on the strength of the filename.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import xml.etree.ElementTree as ET

# The DL380 G3 onboard NIC: Broadcom BCM5703X ("5703S" in HP parlance),
# subsystem 0E11:00CB, marketed as the embedded NC7781.  Established from
# the system BIOS PXE ROM at 0x7A000 (PCIR 14E4:16A7) plus CP024810's own
# tables -- see docs/NIC-CP024810.md section 4.
DL380_G3_NIC = (0x14E4, 0x16A7, 0x0E11, 0x00CB)

ROLE_BY_DIR = {
    "Boot_Code": "Boot Code (BC)",
    "PXE": "PXE / MBA",
    "CLP": "CLP selector",
    "IPMI": "IPMI (ASF)",
    "UMP": "UMP",
    "NCSI": "NCSI",
    "iSCSI": "iSCSI",
}

CONFIG_RE = re.compile(
    r"^([0-9A-Fa-f]{4})-([0-9A-Fa-f]{4})-([0-9A-Fa-f]{4})-([0-9A-Fa-f]{4})"
    r"\s+(\S+)(?:\s+(\S+))?\s*$")


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def format_ids(ids) -> str:
    return "%04X:%04X sub %04X:%04X" % ids


def parse_pci(text: str) -> tuple[int, int, int, int]:
    """Parse ``14E4:16A7:0E11:00CB`` (dashes also accepted)."""
    parts = re.split(r"[:\-]", text.strip())
    if len(parts) != 4:
        raise ValueError("expected VEN:DEV:SUBVEN:SUBDEV, got %r" % text)
    return tuple(int(p, 16) for p in parts)  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Format parsers
# ---------------------------------------------------------------------------

def find_pcir(data: bytes) -> tuple[int, int, int, int, bytes] | None:
    """Locate the real PCIR header in a Broadcom ROM.

    Broadcom ROMs contain decoy ``PCIR`` byte strings inside code (e.g. at
    ROM+0x32, with garbage vendor/length fields), and their real headers
    vary: NetXtreme-I ROMs use the classic 0x18-byte header, NetXtreme-II
    ROMs use a 0x1C-byte (PCI 3.0) header, and the CLP selector ROMs shift
    the header pointers by two bytes.  So: collect every candidate with a
    non-zero vendor/device/class and a header length of at least 0x18,
    then prefer the one the ROM header actually points to (the u16 at
    +0x18, or at +0x1A in the shifted variant).  Returns (offset, vendor,
    device, ds_len, class_bytes).
    """
    candidates = []
    start = 0
    while True:
        i = data.find(b"PCIR", start)
        if i < 0 or i + 0x18 > len(data):
            break
        vendor, device = struct.unpack_from("<HH", data, i + 4)
        ds_len = data[i + 10]
        klass = data[i + 13:i + 16]
        if vendor and device and ds_len >= 0x18 and klass != b"\x00\x00\x00":
            candidates.append((i, vendor, device, ds_len, klass))
        start = i + 1
    if not candidates:
        return None
    for ptr_off in (0x18, 0x1A):
        if len(data) >= ptr_off + 2:
            ptr = struct.unpack_from("<H", data, ptr_off)[0]
            for cand in candidates:
                if cand[0] == ptr:
                    return cand
    return candidates[0]


def parse_rom(data: bytes) -> dict:
    """Validate a PCI option ROM the way the BIOS does (55AA + checksum)."""
    info: dict = {"is_rom": data[:2] == b"\x55\xaa"}
    if not info["is_rom"] or len(data) < 3:
        return info
    declared = data[2] * 512
    info["declared_size"] = declared
    info["checksum_ok"] = (
        declared <= len(data) and (sum(data[:declared]) & 0xFF) == 0)
    pcir = find_pcir(data)
    if pcir:
        off, ven, dev, ds_len, klass = pcir
        info["pcir_offset"] = off
        info["pcir_ids"] = (ven, dev)
        info["pcir_class"] = klass.hex()
    m = (re.search(rb"iSCSI Boot Option ROM Version ([0-9]+\.[0-9]+(?:\.[0-9]+)?)", data)
         or re.search(rb"Boot Agent v([0-9]+\.[0-9]+(?:\.[0-9]+)?)", data))
    if m:
        info["boot_agent_version"] = m.group(1).decode()
    return info


def parse_bc_header(data: bytes) -> dict | None:
    """Parse the NetXtreme-I boot-code header used by the ``NCxxxx`` files.

    Layout (empirically consistent across all 22 NC files in the package):
    dword magic ``66 99 55 AA``; at +0x96 the boot-code version as two
    bytes (major, minor) -- e.g. NC7781_v2.43.bin carries 02 2B there;
    at +0xA0 the four PCI IDs stored as big-endian u16s (device, vendor,
    subsystem-device, subsystem-vendor); then a VPD/manufacturing template
    containing the adapter name.  Returns None for files in the
    NetXtreme-II container format instead.
    """
    if data[:4] != b"\x66\x99\x55\xaa" or len(data) < 0xC0:
        return None
    dev, ven, subdev, subven = struct.unpack_from(">HHHH", data, 0xA0)
    return {"magic": "669955aa", "ids": (ven, dev, subven, subdev),
            "version": "%d.%d" % (data[0x96], data[0x97]),
            "word_at_0x0a": data[0x0A], "word_at_0x0b": data[0x0B]}


def parse_asf_header(data: bytes) -> dict | None:
    """Parse a Broadcom ASF/IPMI/UMP management-firmware container.

    Magic is ``ASF\\x1a`` or ``UMP\\x1a``; a printable version string such
    as ``ASFIPMIc v2.36`` sits at +0x0C.  WinFWUpg refuses to program these
    on the strength of that string, so it is the version that counts.
    """
    if len(data) < 0x20 or data[3:4] != b"\x1a":
        return None
    kind = data[:3].decode("ascii", "replace")
    if kind not in ("ASF", "UMP"):
        return None
    raw = data[0x0C:0x24].split(b"\0")[0]
    try:
        name = raw.decode("ascii")
    except UnicodeDecodeError:
        return None
    if not all(32 <= ord(c) < 127 for c in name):
        return None
    m = re.search(r"v?([0-9]+\.[0-9]+)", name)
    return {"kind": kind, "name": name,
            "version": m.group(1) if m else None,
            "subtype_word": struct.unpack_from("<I", data, 8)[0]}


def classify(relpath: str, data: bytes) -> dict:
    """Classify one firmware file by directory + magic bytes."""
    parts = relpath.replace("\\", "/").split("/")
    role = ROLE_BY_DIR.get(parts[-2] if len(parts) >= 2 else "", "?")
    info: dict = {"role": role, "format": "?", "size": len(data),
                  "sha256": hashlib.sha256(data).hexdigest()}
    if data[:2] == b"\x55\xaa":
        rom = parse_rom(data)
        info["format"] = "PCI ROM (MBA)"
        info["rom"] = {k: rom[k] for k in
                       ("declared_size", "checksum_ok", "boot_agent_version")
                       if k in rom}
        if "pcir_ids" in rom:
            info["rom"]["pcir"] = "%04X:%04X" % rom["pcir_ids"]
        info["version"] = rom.get("boot_agent_version")
    elif data[:4] == b"\x66\x99\x55\xaa":
        bc = parse_bc_header(data)
        info["format"] = "NX1 boot code (6699 header)"
        if bc:
            info["ids"] = format_ids(bc["ids"])
            info["version"] = bc["version"]
    elif data[:4] == b"\xaa\x55\x99\x66":
        info["format"] = "NX2 firmware container (aa55 header)"
    else:
        asf = parse_asf_header(data)
        if asf:
            info["format"] = "%s management container" % asf["kind"]
            info["version"] = asf["version"]
            info["name"] = asf["name"]
        elif relpath.lower().endswith((".bin",)):
            info["format"] = "raw segment image"
    m = re.search(r"_v(\d+\.\d+[A-Za-z]?)(?:\.|$)", os.path.basename(relpath))
    if m and not info.get("version"):
        info["version"] = m.group(1)
    return info


# ---------------------------------------------------------------------------
# Package-level parsers
# ---------------------------------------------------------------------------

def parse_config(path: str) -> list[dict]:
    """Parse one ``*.config`` device->file mapping (``PXE.config`` etc.)."""
    out = []
    with open(path, "r", encoding="ascii", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            m = CONFIG_RE.match(line)
            if not m:
                continue
            ids = tuple(int(m.group(i), 16) for i in (1, 2, 3, 4))
            out.append({"ids": ids, "file": m.group(5),
                        "version": m.group(6)})
    return out


def all_configs(root: str) -> dict[str, list[dict]]:
    """Every ``*.config`` under ``<root>/NIC_FW``, keyed by relative path."""
    found = {}
    fw = os.path.join(root, "NIC_FW")
    for dirpath, _dirs, files in os.walk(fw):
        for fn in sorted(files):
            if fn.lower().endswith(".config"):
                p = os.path.join(dirpath, fn)
                found[os.path.relpath(p, root)] = parse_config(p)
    return found


def locate_case_insensitive(root: str, relpath: str) -> str | None:
    """Resolve ``NIC_FW/iSCSI/nosup.bin`` to the on-disk ``NOSUP.BIN``."""
    cand = os.path.join(root, relpath)
    if os.path.exists(cand):
        return cand
    want = relpath.replace("\\", "/").lower()
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            rel = os.path.relpath(os.path.join(dirpath, fn), root)
            if rel.replace("\\", "/").lower() == want:
                return os.path.join(dirpath, fn)
    return None


def parse_dll_tables(dll_bytes: bytes) -> list[dict]:
    """Decode the 36-byte device tables embedded in ``NicFWUpg.dll``.

    Each record is ``char name[20]; u32 vendor, device, subvendor,
    subdevice``.  Records are found generically (search for the vendor
    dword, verify the name field is printable, keep runs of >= 3 records
    spaced exactly 36 bytes apart) rather than by hardcoding the offset,
    so the parser stays honest if the DLL is ever rebuilt.  Two tables
    exist: the main adapter table and the CLP-name table.
    """
    records = []
    start = 0
    ven_pat = struct.pack("<I", 0x14E4)
    while True:
        i = dll_bytes.find(ven_pat, start)
        if i < 0:
            break
        start = i + 1
        rec_start = i - 20
        if rec_start < 0 or rec_start + 36 > len(dll_bytes):
            continue
        name_raw = dll_bytes[rec_start:rec_start + 20]
        name = name_raw.split(b"\0")[0]
        try:
            name_s = name.decode("ascii")
        except UnicodeDecodeError:
            continue
        if not name_s or not all(32 <= ord(c) < 127 for c in name_s):
            continue
        ven, dev, sv, sd = struct.unpack_from("<IIII", dll_bytes, i)
        if ven != 0x14E4 or not (0 < dev <= 0xFFFF):
            continue
        records.append({"file_offset": rec_start, "name": name_s,
                        "ids": (ven, dev, sv, sd)})
    # Keep only records that belong to a run spaced 36 bytes apart.
    by_start = {r["file_offset"]: r for r in records}
    kept = []
    for r in records:
        prev = by_start.get(r["file_offset"] - 36)
        nxt = by_start.get(r["file_offset"] + 36)
        if prev is not None or nxt is not None:
            r2 = dict(r)
            r2["index_in_run"] = None
            kept.append(r2)
    # Number records within each contiguous run.
    kept.sort(key=lambda r: r["file_offset"])
    idx = 0
    prev_off = None
    for r in kept:
        if prev_off is None or r["file_offset"] != prev_off + 36:
            idx = 0
        r["index_in_run"] = idx
        idx += 1
        prev_off = r["file_offset"]
    return kept


def parse_xml(path: str) -> dict:
    """Parse ``cp024810.xml``: metadata, supported devices, version table."""
    tree = ET.parse(path)
    root = tree.getroot()
    meta: dict = {}
    ver = root.find("version")
    if ver is not None:
        meta["version"] = ver.get("value")
        meta["revision"] = ver.get("revision")
    rd = root.find("release_date")
    if rd is not None:
        meta["release_date"] = "%s-%s-%s" % (
            rd.get("year"), rd.get("month"), rd.get("day"))
    for e in root.iter("name_xlate"):
        if e.get("lang") == "en" and e.text:
            meta["name"] = e.text.strip()
            break
    devices = []
    for sd in root.iter("supported_device"):
        d = {}
        for x in sd.iter("supported_device_data"):
            try:
                d[x.get("name")] = int((x.text or "0").strip(), 16)
            except ValueError:
                pass
        if len(d) == 4:
            devices.append((d["ven"], d["dev"], d["subven"], d["subdev"]))
    products = [p.get("rom") for p in root.iter("product")]
    meta["product_roms"] = sorted(set(products))
    meta["supported_devices"] = devices
    # Documentation version table: NIC | BC | PXE | CLP | iSCSI | IPMI | UMP | NCSI
    meta["doc_table"] = []
    for e in root.iter("documentation_notes_xlate"):
        if e.get("lang") != "en":
            continue
        html = "".join(e.itertext())
        for row in re.findall(r"(?is)<TR[^>]*>(.*?)</TR>", html):
            cells = [re.sub(r"<[^>]+>", "", c).strip()
                     for c in re.findall(r"(?is)<TD[^>]*>(.*?)</TD>", row)]
            if len(cells) == 8 and cells[0] != "NIC":
                meta["doc_table"].append({
                    "nic": cells[0], "BC": cells[1], "PXE": cells[2],
                    "CLP": cells[3], "iSCSI": cells[4], "IPMI": cells[5],
                    "UMP": cells[6], "NCSI": cells[7]})
        break
    return meta


def adapter_key(name: str) -> str:
    """Normalise ``HP NC7781 ...`` / ``Compaq NC7781 ...`` to ``NC7781``."""
    m = re.match(r"(?:HP |Compaq )?(NC[0-9A-Za-z]+)", name or "")
    return m.group(1).upper() if m else (name or "").upper()


# ---------------------------------------------------------------------------
# Resolution: which files apply to a given PCI ID tuple?
# ---------------------------------------------------------------------------

def resolve(root: str, ids: tuple[int, int, int, int]) -> dict:
    plan: dict = {"pci": format_ids(ids), "ids": list(ids),
                  "sources": {}, "files": [], "warnings": []}
    # Source 1: cp024810.xml supported-device list.
    xml_path = locate_case_insensitive(root, "cp024810.xml")
    meta = parse_xml(xml_path) if xml_path else {}
    plan["sources"]["xml_supported"] = ids in meta.get("supported_devices", [])
    plan["package"] = {k: meta.get(k) for k in
                       ("name", "version", "revision", "release_date")}
    # Source 2: *.config mappings.
    cfg_hits = []
    seen_paths = set()
    for cfg_rel, entries in sorted(all_configs(root).items()):
        cfg_dir = os.path.dirname(cfg_rel)
        for e in entries:
            if e["ids"] == ids:
                rel = os.path.join(cfg_dir, e["file"])
                disk = locate_case_insensitive(root, rel)
                cfg_hits.append({"config": cfg_rel, "file": e["file"],
                                 "version": e["version"],
                                 "resolved": disk})
                if disk:
                    seen_paths.add(os.path.relpath(disk, root))
    plan["sources"]["config_hits"] = cfg_hits
    # Source 3: NicFWUpg.dll device tables.
    dll_path = locate_case_insensitive(root, "NicFWUpg.dll")
    dll_names = []
    if dll_path:
        for r in parse_dll_tables(_read_bytes(dll_path)):
            if r["ids"] == ids:
                dll_names.append(r["name"])
    plan["sources"]["dll_names"] = dll_names
    # Source 4: documentation version table (by adapter name from source 3).
    rows = []
    for name in dll_names:
        for row in meta.get("doc_table", []):
            if adapter_key(row["nic"]) == adapter_key(name):
                rows.append(row)
    plan["sources"]["doc_rows"] = rows
    # Source 5: boot-code files whose *internal* PCI IDs match.
    bc_dir = os.path.join(root, "NIC_FW", "Boot_Code")
    internal_hits = []
    if os.path.isdir(bc_dir):
        for fn in sorted(os.listdir(bc_dir)):
            p = os.path.join(bc_dir, fn)
            if not os.path.isfile(p):
                continue
            bc = parse_bc_header(_read_bytes(p))
            if bc and bc["ids"] == ids:
                internal_hits.append(os.path.relpath(p, root))
                seen_paths.add(os.path.relpath(p, root))
    plan["sources"]["bc_internal_header_hits"] = internal_hits
    # Assemble the deduplicated file list with classification.
    cfg_version = {}
    for h in cfg_hits:
        if h["resolved"]:
            cfg_version[os.path.relpath(h["resolved"], root)] = h["version"]
    for rel in sorted(seen_paths):
        disk = os.path.join(root, rel)
        data = _read_bytes(disk)
        info = classify(rel, data)
        entry = {"path": rel.replace("\\", "/"), "role": info["role"],
                 "format": info["format"], "size": info["size"],
                 "sha256": info["sha256"]}
        if info.get("version"):
            entry["version"] = info["version"]
        if cfg_version.get(rel):
            entry["version"] = cfg_version[rel]
        if info.get("ids"):
            entry["internal_ids"] = info["ids"]
        entry["internal_ids_match"] = (
            None if "ids" not in info else info["ids"] == format_ids(ids))
        plan["files"].append(entry)
    roles = {f["role"] for f in plan["files"]}
    if not any("PXE" in r for r in roles):
        plan["warnings"].append(
            "No PXE/MBA image is selected for this PCI ID in CP024810. "
            "On the DL380 G3, PXE is provided by the Intel Boot Agent ROM "
            "in the system BIOS (flash 0x7A000), not by NIC NVRAM -- see "
            "docs/NIC-CP024810.md. Do not substitute another adapter's PXE.")
    if not plan["sources"]["xml_supported"]:
        plan["warnings"].append(
            "This PCI ID tuple is not in cp024810.xml (<supported_devices>); "
            "the Smart Component installer would refuse to run.")
    return plan


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

def verify(root: str, exe: str | None) -> tuple[list[tuple[str, bool, str]], int]:
    checks: list[tuple[str, bool, str]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, ok, detail))

    # 1. The .exe ZIP overlay must match the extracted directory exactly.
    if exe and os.path.exists(exe):
        import zipfile
        mismatches = []
        with zipfile.ZipFile(exe) as zf:
            infos = [i for i in zf.infolist() if not i.filename.endswith("/")]
            zip_names = set()
            for i in infos:
                zip_names.add(i.filename.lower())
                data = zf.read(i.filename)
                disk = locate_case_insensitive(root, i.filename)
                if not disk:
                    mismatches.append("%s: missing on disk" % i.filename)
                elif hashlib.sha256(_read_bytes(disk)).digest() != \
                        hashlib.sha256(data).digest():
                    mismatches.append("%s: hash differs" % i.filename)
        extra = []
        for dirpath, _d, files in os.walk(root):
            for fn in files:
                rel = os.path.relpath(os.path.join(dirpath, fn), root)
                if rel.replace("\\", "/").lower() not in zip_names:
                    extra.append(rel)
        add("exe ZIP overlay == extracted directory (%d files)"
            % len(infos), not mismatches and not extra,
            "; ".join((mismatches + extra)[:4]))
    else:
        add("exe ZIP overlay check", False, "no .exe found next to the directory")

    # 2. Every *.config reference resolves to a real file.
    missing = []
    total_refs = 0
    for cfg_rel, entries in all_configs(root).items():
        cfg_dir = os.path.dirname(cfg_rel)
        for e in entries:
            total_refs += 1
            if not locate_case_insensitive(
                    root, os.path.join(cfg_dir, e["file"])):
                missing.append("%s -> %s" % (cfg_rel, e["file"]))
    add("all *.config references resolve (%d refs)" % total_refs,
        not missing, "; ".join(missing[:4]))

    fw_files = []
    fw_root = os.path.join(root, "NIC_FW")
    for dirpath, _d, files in os.walk(fw_root):
        for fn in sorted(files):
            if not fn.lower().endswith(".config"):
                fw_files.append(os.path.join(dirpath, fn))

    # 3. PCI ROM images: 55AA signature, clean checksum, real PCIR header.
    rom_bad = []
    rom_count = 0
    for p in fw_files:
        data = _read_bytes(p)
        if data[:2] != b"\x55\xaa":
            continue
        rom_count += 1
        info = parse_rom(data)
        if not info.get("checksum_ok") or "pcir_ids" not in info:
            rom_bad.append(os.path.relpath(p, root))
    add("PCI ROM checksums + PCIR headers (%d ROMs)" % rom_count,
        not rom_bad, ", ".join(rom_bad[:4]))

    # 4. NX1 boot-code files: 6699 magic and a plausible vendor ID.
    bc_bad = []
    bc_count = 0
    for p in fw_files:
        data = _read_bytes(p)
        if data[:4] != b"\x66\x99\x55\xaa":
            continue
        bc_count += 1
        bc = parse_bc_header(data)
        if not bc or bc["ids"][0] != 0x14E4:
            bc_bad.append(os.path.relpath(p, root))
    add("NX1 boot-code headers (%d files)" % bc_count, not bc_bad,
        ", ".join(bc_bad[:4]))

    # 5. ASF/IPMI/UMP containers carry a printable version string.
    asf_bad = []
    asf_count = 0
    for p in fw_files:
        data = _read_bytes(p)
        if parse_asf_header(data):
            asf_count += 1
        elif data[3:4] == b"\x1a" and data[:3] in (b"ASF", b"UMP"):
            asf_bad.append(os.path.relpath(p, root))
    add("ASF/IPMI/UMP containers (%d files)" % asf_count, not asf_bad,
        ", ".join(asf_bad[:4]))

    # 6. NicFWUpg.dll device tables decode, and contain the G3 NIC.
    dll_path = locate_case_insensitive(root, "NicFWUpg.dll")
    g3_name = None
    table_count = 0
    if dll_path:
        recs = parse_dll_tables(_read_bytes(dll_path))
        table_count = len(recs)
        for r in recs:
            if r["ids"] == DL380_G3_NIC:
                g3_name = r["name"]
    add("NicFWUpg.dll tables decode (%d records)" % table_count,
        table_count >= 30, "")
    add("DL380 G3 NIC in DLL table as %s" % (g3_name or "?"),
        g3_name == "NC7781", "")

    # 7. cp024810.xml agrees: G3 supported, NC7781 has no NIC-side PXE.
    xml_path = locate_case_insensitive(root, "cp024810.xml")
    xml_ok = doc_ok = False
    if xml_path:
        meta = parse_xml(xml_path)
        xml_ok = DL380_G3_NIC in meta["supported_devices"]
        rows = [r for r in meta["doc_table"]
                if adapter_key(r["nic"]) == "NC7781"]
        doc_ok = bool(rows) and all(r["PXE"] == "n/a" for r in rows)
    add("cp024810.xml lists the G3 NIC as supported", xml_ok, "")
    add("doc table: NC7781 PXE is n/a (PXE lives in system BIOS)", doc_ok, "")

    # 8. The G3 boot-code file's internal IDs match the G3 NIC exactly.
    bc_path = locate_case_insensitive(
        root, "NIC_FW/Boot_Code/NC7781_v2.43.bin")
    bc_ok = False
    if bc_path:
        bc = parse_bc_header(_read_bytes(bc_path))
        bc_ok = bool(bc) and bc["ids"] == DL380_G3_NIC
    add("NC7781_v2.43.bin internal IDs == DL380 G3 NIC", bc_ok, "")

    failures = sum(1 for _n, ok, _d in checks if not ok)
    return checks, failures


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_inventory(args) -> int:
    root = args.root
    rows = []
    for dirpath, _d, files in os.walk(os.path.join(root, "NIC_FW")):
        for fn in sorted(files):
            if fn.lower().endswith(".config"):
                continue
            p = os.path.join(dirpath, fn)
            rel = os.path.relpath(p, root)
            info = classify(rel, _read_bytes(p))
            rows.append((rel, info))
    for rel, info in rows:
        extra = []
        if info.get("version"):
            extra.append("v%s" % info["version"])
        if info.get("ids"):
            extra.append(info["ids"])
        if info.get("rom", {}).get("pcir"):
            extra.append("PCIR " + info["rom"]["pcir"])
        print("%-46s %7d  %-28s %-24s %s" % (
            rel, info["size"], info["role"], info["format"], " ".join(extra)))
    print("\n%d firmware files under NIC_FW/" % len(rows))
    return 0


def cmd_verify(args) -> int:
    exe = args.exe
    if exe is None:
        cand = args.root.rstrip("/") + ".exe"
        exe = cand if os.path.exists(cand) else None
    checks, failures = verify(args.root, exe)
    for name, ok, detail in checks:
        print("[%s] %s%s" % ("PASS" if ok else "FAIL", name,
                             (" -- " + detail) if detail else ""))
    print("\n%d check(s) failed" % failures)
    return 1 if failures else 0


def cmd_match(args) -> int:
    ids = parse_pci(args.pci) if args.pci else DL380_G3_NIC
    plan = resolve(args.root, ids)
    if args.json:
        print(json.dumps(plan, indent=2))
        return 0
    pkg = plan["package"]
    print("PCI ID    : %s" % plan["pci"])
    if pkg.get("name"):
        print("Package   : %s v%s%s (%s)" % (
            pkg["name"], pkg.get("version"), pkg.get("revision") or "",
            pkg.get("release_date")))
    src = plan["sources"]
    print("xml       : %s" % ("supported" if src["xml_supported"] else "NOT listed"))
    print("dll table : %s" % (", ".join(src["dll_names"]) or "(no match)"))
    for row in src["doc_rows"]:
        print("doc table : %s BC=%s PXE=%s IPMI=%s" % (
            row["nic"], row["BC"], row["PXE"], row["IPMI"]))
    print()
    if plan["files"]:
        print("%-48s %-16s %-8s %s" % ("file", "role", "version", "sha256[:12]"))
        for f in plan["files"]:
            print("%-48s %-16s %-8s %s" % (
                f["path"], f["role"], f.get("version", "-"),
                f["sha256"][:12]))
    else:
        print("No firmware files selected for this PCI ID.")
    for w in plan["warnings"]:
        print("\n!! %s" % w)
    return 0


def cmd_tables(args) -> int:
    dll_path = locate_case_insensitive(args.root, "NicFWUpg.dll")
    if not dll_path:
        print("NicFWUpg.dll not found under %s" % args.root, file=sys.stderr)
        return 2
    recs = parse_dll_tables(_read_bytes(dll_path))
    run_start = None
    for r in recs:
        if run_start is None or r["index_in_run"] == 0:
            print("--- table at file offset %#x ---" % r["file_offset"])
            run_start = r["file_offset"]
        mark = "  <-- DL380 G3 onboard NIC" if r["ids"] == DL380_G3_NIC else ""
        print("%-14s %s%s" % (r["name"], format_ids(r["ids"]), mark))
    return 0


def cmd_extract(args) -> int:
    ids = parse_pci(args.pci) if args.pci else DL380_G3_NIC
    plan = resolve(args.root, ids)
    if not plan["files"]:
        print("nothing matched %s; refusing to write an empty extract"
              % plan["pci"], file=sys.stderr)
        return 1
    os.makedirs(args.outdir, exist_ok=True)
    for f in plan["files"]:
        dst = os.path.join(args.outdir, f["path"])
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(os.path.join(args.root, f["path"]), dst)
        # Re-verify the copy byte-for-byte against the plan hash.
        got = hashlib.sha256(_read_bytes(dst)).hexdigest()
        if got != f["sha256"]:
            print("COPY MISMATCH: %s" % f["path"], file=sys.stderr)
            return 1
    with open(os.path.join(args.outdir, "plan.json"), "w") as fh:
        json.dump(plan, fh, indent=2)
    lines = ["# CP024810 extract for %s" % plan["pci"], "",
             "Matched files (hash-verified copies):", ""]
    for f in plan["files"]:
        lines.append("- `%s` -- %s v%s, %d bytes, sha256 `%s`" % (
            f["path"], f["role"], f.get("version", "?"), f["size"],
            f["sha256"]))
    lines += ["", "Warnings:"]
    lines += ["- !! %s" % w for w in plan["warnings"]] or ["- (none)"]
    lines += ["",
              "Flashing note: CP024810's own updater needs Windows + the",
              "Broadcom BMAPI driver and writes NIC NVRAM through it. This",
              "extract is the file-resolution step only; read",
              "docs/NIC-CP024810.md (section 6) before programming anything,",
              "and back up the current NVRAM (`restorenvram` image) first."]
    with open(os.path.join(args.outdir, "SUMMARY.md"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("extracted %d file(s) to %s (see plan.json / SUMMARY.md)"
          % (len(plan["files"]), args.outdir))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default="cp024810",
                    help="extracted SoftPaq directory (default: cp024810)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("inventory", help="classify every NIC_FW file")
    pv = sub.add_parser("verify", help="integrity + cross-source checks")
    pv.add_argument("--exe", default=None,
                    help="SoftPaq .exe (default: <root>.exe if present)")
    pm = sub.add_parser("match", help="resolve firmware for a PCI ID tuple")
    pm.add_argument("--pci", default=None,
                    help="VEN:DEV:SUBVEN:SUBDEV (default: DL380 G3 onboard NIC)")
    pm.add_argument("--json", action="store_true")
    sub.add_parser("tables", help="dump NicFWUpg.dll device tables")
    pe = sub.add_parser("extract", help="copy matched files + plan.json")
    pe.add_argument("--pci", default=None)
    pe.add_argument("--outdir", required=True)
    args = ap.parse_args(argv)
    if not os.path.isdir(args.root):
        print("error: %s is not a directory (run from the repo root, or "
              "pass --root)" % args.root, file=sys.stderr)
        return 2
    handler = {"inventory": cmd_inventory, "verify": cmd_verify,
               "match": cmd_match, "tables": cmd_tables,
               "extract": cmd_extract}[args.cmd]
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
