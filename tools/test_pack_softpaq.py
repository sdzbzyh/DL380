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


if __name__ == "__main__":
    unittest.main()
