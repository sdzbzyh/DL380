"""Tests for rebuilding a factory-format SoftPaq .exe.

    python3 -m unittest discover -s tools -v
"""

import io
import os
import struct
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(__file__))

import pack_softpaq
import test_package_ipxe_bios as tpkg

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.join(HERE, "cp005041.exe")


def stock_exe():
    with open(EXE, "rb") as fh:
        return fh.read()


def modified_container():
    """A package_ipxe_bios build with a synthetic ROM (valid container)."""
    result = tpkg.pkg.build_package(tpkg.stock_blob(), tpkg.make_rom())
    return result["container"]


class BuildSoftpaqTests(unittest.TestCase):
    def test_replaces_only_the_rom_entry(self):
        stock = stock_exe()
        repl = modified_container()
        result = pack_softpaq.build_softpaq(stock, repl)
        new = result["exe"]

        zold = zipfile.ZipFile(io.BytesIO(stock))
        znew = zipfile.ZipFile(io.BytesIO(new))
        self.assertEqual(znew.namelist(), zold.namelist())
        self.assertEqual(znew.read("CPQP2901.92F"), repl)
        for name in zold.namelist():
            if name != "CPQP2901.92F":
                self.assertEqual(znew.read(name), zold.read(name), name)
        for info in znew.infolist():
            self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED)

    def test_stub_is_factory_except_signature_and_checksum(self):
        stock = stock_exe()
        result = pack_softpaq.build_softpaq(stock, modified_container())
        new = result["exe"]
        lay = pack_softpaq._pe_layout(stock)
        stub_old = stock[:lay["stub_end"]]
        stub_new = new[:lay["stub_end"]]
        diffs = [i for i in range(lay["stub_end"]) if stub_old[i] != stub_new[i]]
        allowed = set(range(lay["security_dir_off"], lay["security_dir_off"] + 8)) | \
            set(range(lay["checksum_off"], lay["checksum_off"] + 4))
        self.assertTrue(diffs, "stub must differ in security dir / checksum")
        self.assertTrue(all(i in allowed for i in diffs), [hex(i) for i in diffs])
        self.assertEqual(struct.unpack_from("<II", new, lay["security_dir_off"]), (0, 0))
        self.assertEqual(struct.unpack_from("<I", new, lay["checksum_off"])[0],
                         pack_softpaq.pe_checksum(new))

    def test_zip_offsets_are_file_absolute_like_factory(self):
        # Regression test: cpqstub's unzipper seeks to the stored offsets
        # verbatim.  The factory file stores file-absolute offsets (first
        # local header at 0x1F000, right after the stub); ZIP-relative
        # offsets make the stub report "A package definition file was
        # not found.  The file is not a valid Package."
        stock = stock_exe()
        result = pack_softpaq.build_softpaq(stock, modified_container())
        new = result["exe"]
        lay = pack_softpaq._pe_layout(stock)
        stub_len = lay["stub_end"]
        self.assertEqual(new[stub_len:stub_len + 4], b"PK\x03\x04")
        eocd, cd_size, cd_off, entries = pack_softpaq._zip_central_offsets(new)
        self.assertEqual(cd_off, eocd - cd_size)
        self.assertEqual(entries[0][1], stub_len)
        for _pos, hoff in entries:
            self.assertEqual(new[hoff:hoff + 4], b"PK\x03\x04")
        # And the stock file itself uses the same convention.
        s_end = stock.rfind(b"PK\x05\x06") + 22
        _se, _ss, _so, s_entries = pack_softpaq._zip_central_offsets(stock[:s_end])
        self.assertEqual(s_entries[0][1], stub_len)

    def test_pe_checksum_matches_factory_file(self):
        # The algorithm was verified against the untouched factory exe.
        stock = stock_exe()
        lay = pack_softpaq._pe_layout(stock)
        stored = struct.unpack_from("<I", stock, lay["checksum_off"])[0]
        self.assertEqual(stored, pack_softpaq.pe_checksum(stock))

    def test_rejects_garbage_container(self):
        with self.assertRaises(ValueError):
            pack_softpaq.build_softpaq(stock_exe(), b"not a rompaq container")

    def test_rejects_exe_without_zip(self):
        with self.assertRaises(ValueError):
            pack_softpaq.build_softpaq(tpkg.stock_blob(), modified_container())

    def test_stock_replacement_is_flagged_identical(self):
        result = pack_softpaq.build_softpaq(stock_exe(), tpkg.stock_blob())
        self.assertTrue(result["entry_identical_to_stock"])
        self.assertTrue(result["unsigned"])

    # -- --relax-os -----------------------------------------------------
    def test_relax_os_xml_gains_nt6_rows_and_keeps_stock_rows(self):
        stock = stock_exe()
        repl = modified_container()
        result = pack_softpaq.build_softpaq(stock, repl, relax_os=True)
        self.assertTrue(result["relax_os"])
        self.assertTrue(result["xml_changed"])
        self.assertEqual(set(result["os_patched_entries"]),
                         {"cpqsetup.exe", "cqsfbase.dll"})

        zold = zipfile.ZipFile(io.BytesIO(stock))
        znew = zipfile.ZipFile(io.BytesIO(result["exe"]))
        self.assertEqual(znew.namelist(), zold.namelist())
        self.assertEqual(znew.read("CPQP2901.92F"), repl)

        xml_old = zold.read("cp005041.xml")
        xml_new = znew.read("cp005041.xml")
        # Stock XML starts with "<?xml" (no BOM); relax_xml preserves that.
        self.assertEqual(xml_new[:5], xml_old[:5])
        text = xml_new.decode("utf-8-sig")
        # Top-level display list still has the stock rows, plus the two
        # attested NT 6.0 rows (keys/labels verbatim from cp023366.xml).
        for name in ("Microsoft Windows 2000",
                     "Microsoft Windows Server 2003",
                     "Microsoft Windows NT 4.0",
                     "Microsoft Windows Server 2008 W32",
                     "Microsoft Windows Server 2008 x64"):
            self.assertIn(name, text)
        self.assertIn('<operating_system key="1134">', text)
        self.assertIn('<operating_system key="1136">', text)
        # Prerequisites gain nt / nt_x86-64 6.1 (and 6.0) alongside stock 5.1.
        for frag in ('major="6" minor="1"', 'major="6" minor="0"',
                     'major="5" minor="1"'):
            self.assertIn(frag, text)
        self.assertEqual(text.count('major="6" minor="1"'), 2)  # nt + x64
        # Every stock prerequisite row is still present verbatim.
        for frag in ('major="5" minor="2"', 'major="5" minor="0"',
                     'major="4" minor="0"'):
            self.assertIn(frag, text)

    def test_relax_os_patches_only_the_gate_bytes(self):
        stock = stock_exe()
        result = pack_softpaq.build_softpaq(stock, modified_container(),
                                             relax_os=True)
        zold = zipfile.ZipFile(io.BytesIO(stock))
        znew = zipfile.ZipFile(io.BytesIO(result["exe"]))
        for name, rows in pack_softpaq.OS_PATCHES.items():
            old = zold.read(name)
            new = znew.read(name)
            diffs = [i for i in range(len(old)) if old[i] != new[i]]
            want = sorted({off for off, _w, _r, _why in rows})
            self.assertEqual(diffs, want, name)
            for off, stock_b, repl_b, _why in rows:
                self.assertEqual(old[off:off + 2], stock_b, name)
                self.assertEqual(new[off:off + 2], repl_b, name)
        # Entries we must not touch stay byte-identical.
        for name in ("cpqftbl.sys", "cpqpsmi.sys", "CPQSFP29.CFG",
                     "readme.txt"):
            self.assertEqual(znew.read(name), zold.read(name), name)

    def test_relax_xml_is_idempotent_and_keeps_stock_rows(self):
        zold = zipfile.ZipFile(io.BytesIO(stock_exe()))
        xml = zold.read("cp005041.xml")
        once = pack_softpaq.relax_xml(xml)
        twice = pack_softpaq.relax_xml(once)
        self.assertEqual(once, twice)
        self.assertNotEqual(once, xml)
        text = once.decode("utf-8-sig")
        for name in ("Microsoft Windows Server 2003",
                     "Microsoft Windows 2000"):
            self.assertIn(name, text)

    def test_relax_os_rejects_unknown_binary(self):
        # Corrupt one expected gate byte: the pack must fail, not "fix" it.
        stock = bytearray(stock_exe())
        z = zipfile.ZipFile(io.BytesIO(bytes(stock)))
        setup = bytearray(z.read("cpqsetup.exe"))
        setup[0x7257] = 0x90
        with self.assertRaises(ValueError):
            pack_softpaq.patch_os_gates("cpqsetup.exe", bytes(setup))

    def test_without_relax_os_binaries_and_xml_are_stock(self):
        stock = stock_exe()
        result = pack_softpaq.build_softpaq(stock, modified_container())
        self.assertFalse(result["relax_os"])
        self.assertEqual(result["os_patched_entries"], [])
        self.assertFalse(result["xml_changed"])
        zold = zipfile.ZipFile(io.BytesIO(stock))
        znew = zipfile.ZipFile(io.BytesIO(result["exe"]))
        for name in ("cpqsetup.exe", "cqsfbase.dll", "cp005041.xml"):
            self.assertEqual(znew.read(name), zold.read(name), name)


if __name__ == "__main__":
    unittest.main()
