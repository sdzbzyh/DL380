"""Tests for the CP024810 NIC firmware analyser.

Two layers: synthetic fixtures for the format parsers (so the logic is
tested even without the 4.5 MB SoftPaq), and real-package tests that pin
the DL380 G3 resolution chain -- the one that must not silently change,
because selecting the wrong file for the onboard NIC is how a working
adapter gets bricked.
"""

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import nic_fw as N

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(REPO, "cp024810")
PKG_EXE = os.path.join(REPO, "cp024810.exe")
HAVE_PKG = os.path.isdir(PKG)


def make_bc(dev=0x16A7, ven=0x14E4, subdev=0x00CB, subven=0x0E11, size=8192):
    b = bytearray(b"\x66\x99\x55\xaa" + b"\x00" * (size - 4))
    struct.pack_into(">HHHH", b, 0xA0, dev, ven, subdev, subven)
    b[0x96] = 2
    b[0x97] = 43
    return bytes(b)


def make_rom(dev=0x1645, size512=16, ds_len=0x18):
    """Minimal PCI ROM: 55AA, PCIR at 0x40, checksum-clean over declared size."""
    declared = size512 * 512
    b = bytearray(declared)
    b[0:2] = b"\x55\xaa"
    b[2] = size512
    struct.pack_into("<H", b, 0x18, 0x40)          # PCIR pointer
    b[0x40:0x44] = b"PCIR"
    struct.pack_into("<HH", b, 0x44, 0x14E4, dev)
    b[0x40 + 10] = ds_len
    b[0x40 + 14] = 0x02                             # class 0x020000
    msg = b"HP Ethernet Boot Agent v3.2.2\x00"
    b[0x80:0x80 + len(msg)] = msg
    b[3] = (-sum(b[:declared])) & 0xFF              # fix checksum byte area
    # Recompute properly: byte 3 participates, so adjust until sum == 0.
    b[3] = 0
    b[3] = (-sum(b[:declared])) & 0xFF
    return bytes(b)


class BcHeader(unittest.TestCase):
    def test_ids_are_big_endian_at_0xa0(self):
        bc = N.parse_bc_header(make_bc())
        self.assertEqual(bc["ids"], (0x14E4, 0x16A7, 0x0E11, 0x00CB))

    def test_version_bytes_at_0x96(self):
        bc = N.parse_bc_header(make_bc())
        self.assertEqual(bc["version"], "2.43")

    def test_wrong_magic_rejected(self):
        self.assertIsNone(N.parse_bc_header(b"\x55\xaa" + b"\x00" * 9000))
        self.assertIsNone(N.parse_bc_header(b"\xaa\x55\x99\x66" + b"\x00" * 9000))


class RomParsing(unittest.TestCase):
    def test_checksum_and_pcir(self):
        info = N.parse_rom(make_rom())
        self.assertTrue(info["checksum_ok"])
        self.assertEqual(info["pcir_ids"], (0x14E4, 0x1645))
        self.assertEqual(info["boot_agent_version"], "3.2.2")

    def test_pci30_header_length_accepted(self):
        # NetXtreme-II ROMs use ds_len 0x1C at PCIR+10 (real offset 0x40+10).
        b = bytearray(make_rom(ds_len=0x1C))
        info = N.parse_rom(bytes(b))
        self.assertEqual(info["pcir_ids"], (0x14E4, 0x1645))

    def test_decoy_pcir_ignored(self):
        b = bytearray(make_rom())
        b[0x20:0x24] = b"PCIR"                      # decoy before the real one
        struct.pack_into("<HH", b, 0x24, 0xA48D, 0x0024)
        struct.pack_into("<H", b, 0x18, 0x40)       # header still points at real
        b[3] = 0
        b[3] = (-sum(b)) & 0xFF
        info = N.parse_rom(bytes(b))
        self.assertEqual(info["pcir_ids"], (0x14E4, 0x1645))

    def test_bad_checksum_detected(self):
        b = bytearray(make_rom())
        b[100] ^= 0xFF
        self.assertFalse(N.parse_rom(bytes(b))["checksum_ok"])


class AsfHeader(unittest.TestCase):
    def test_ipmi_container(self):
        data = b"ASF\x1a" + b"\x00" * 8 + b"ASFIPMIc v2.36\x00" + b"\x00" * 256
        h = N.parse_asf_header(data)
        self.assertEqual(h["kind"], "ASF")
        self.assertEqual(h["version"], "2.36")

    def test_non_asf_rejected(self):
        self.assertIsNone(N.parse_asf_header(b"MZ" + b"\x00" * 500))


class DllTableScan(unittest.TestCase):
    def test_synthetic_run(self):
        blob = bytearray(b"\x00" * 8192)
        recs = [("bc06c", (0x14E4, 0x164A, 0x103C, 0x3101)),
                ("NC7781", (0x14E4, 0x16A7, 0x0E11, 0x00CB)),
                ("NC7782", (0x14E4, 0x1648, 0x0E11, 0x00D0))]
        base = 0x1000
        for i, (name, ids) in enumerate(recs):
            o = base + i * 36
            blob[o:o + len(name)] = name.encode()
            struct.pack_into("<IIII", blob, o + 20, *ids)
        found = N.parse_dll_tables(bytes(blob))
        got = {(r["name"], r["ids"]) for r in found}
        self.assertEqual(got, set(recs))


class PciParsing(unittest.TestCase):
    def test_colons_and_dashes(self):
        self.assertEqual(N.parse_pci("14E4:16A7:0E11:00CB"), N.DL380_G3_NIC)
        self.assertEqual(N.parse_pci("14e4-16a7-0e11-00cb"), N.DL380_G3_NIC)


@unittest.skipUnless(HAVE_PKG, "cp024810 not present")
class RealPackage(unittest.TestCase):
    """Pin the G3 resolution chain against the shipped package."""

    def test_g3_bc_internal_ids(self):
        data = open(os.path.join(PKG, "NIC_FW/Boot_Code/NC7781_v2.43.bin"), "rb").read()
        bc = N.parse_bc_header(data)
        self.assertEqual(bc["ids"], N.DL380_G3_NIC)

    def test_b0_twin_is_a_different_device(self):
        # NC7781_B0_v2.43.bin differs from NC7781_v2.43.bin in ~100 bytes;
        # the device word is one of them (16C7, not the G3's 16A7).
        data = open(os.path.join(PKG, "NIC_FW/Boot_Code/NC7781_B0_v2.43.bin"), "rb").read()
        bc = N.parse_bc_header(data)
        self.assertEqual(bc["ids"], (0x14E4, 0x16C7, 0x0E11, 0x00CB))

    def test_g3_match_selects_bc_and_ipmi_only(self):
        plan = N.resolve(PKG, N.DL380_G3_NIC)
        paths = [f["path"] for f in plan["files"]]
        self.assertIn("NIC_FW/Boot_Code/NC7781_v2.43.bin", paths)
        self.assertIn("NIC_FW/IPMI/IPMI_v2.36.bin", paths)
        self.assertFalse(any("PXE" in p for p in paths),
                         "G3 NIC must not be matched to any PXE image")
        self.assertTrue(plan["sources"]["xml_supported"])
        self.assertIn("NC7781", plan["sources"]["dll_names"])
        self.assertTrue(any(w.startswith("No PXE") for w in plan["warnings"]))

    def test_nc7770_match_includes_pxe(self):
        plan = N.resolve(PKG, (0x14E4, 0x1645, 0x0E11, 0x007C))
        paths = [f["path"] for f in plan["files"]]
        self.assertIn("NIC_FW/PXE/PXE_SR_v3.2.2.bin", paths)
        self.assertIn("NIC_FW/Boot_Code/NC7770_v2.19.bin", paths)

    def test_unknown_pci_matches_nothing(self):
        plan = N.resolve(PKG, (0x8086, 0x100E, 0x0E11, 0x0001))
        self.assertEqual(plan["files"], [])
        self.assertFalse(plan["sources"]["xml_supported"])

    def test_dll_table_has_g3_row(self):
        recs = N.parse_dll_tables(open(os.path.join(PKG, "NicFWUpg.dll"), "rb").read())
        named = {r["name"]: r["ids"] for r in recs}
        self.assertEqual(named.get("NC7760"), (0x14E4, 0x16A6, 0x0E11, 0x00BB))
        g3 = [r["name"] for r in recs if r["ids"] == N.DL380_G3_NIC]
        self.assertEqual(g3, ["NC7781"])

    def test_all_roms_checksum_clean(self):
        checked = 0
        for dirpath, _d, files in os.walk(os.path.join(PKG, "NIC_FW")):
            for fn in files:
                p = os.path.join(dirpath, fn)
                data = open(p, "rb").read()
                if data[:2] == b"\x55\xaa":
                    checked += 1
                    info = N.parse_rom(data)
                    self.assertTrue(info["checksum_ok"], fn)
                    self.assertIn("pcir_ids", info, fn)
        self.assertGreaterEqual(checked, 20)

    def test_verify_passes(self):
        exe = PKG_EXE if os.path.exists(PKG_EXE) else None
        _checks, failures = N.verify(PKG, exe)
        self.assertEqual(failures, 0)


if __name__ == "__main__":
    unittest.main()
