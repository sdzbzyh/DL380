"""Tests for the iPXE-into-BIOS packaging tool.  Run with:

    python3 -m unittest discover -s tools -v
"""

import json
import os
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import cpqrom
import optrom
import package_ipxe_bios as pkg

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STOCK = os.path.join(HERE, "cp005041", "CPQP2901.92F")


def stock_blob():
    with open(STOCK, "rb") as fh:
        return fh.read()


def make_rom(size=0x8000, vendor=0x14E4, device=0x16A7, cls=b"\x00\x00\x02",
             pcir_len=0x18):
    """Synthetic PCI ROM mimicking iPXE layout (PCIR pointer at +0x18)."""
    rom = bytearray(size)
    rom[0:2] = b"\x55\xaa"
    rom[2] = size // 512
    rom[3] = 0xEB  # short jump to init
    struct.pack_into("<H", rom, 0x18, 0x40)          # PCIR pointer
    rom[0x40:0x44] = b"PCIR"
    struct.pack_into("<HH", rom, 0x44, vendor, device)
    struct.pack_into("<H", rom, 0x4A, pcir_len)      # PCIR length
    rom[0x4D:0x50] = cls
    struct.pack_into("<H", rom, 0x50, size // 512)   # PCIR image length
    struct.pack_into("<H", rom, 0x54, 0x8000)        # last-image indicator
    rom[0x60:0x64] = b"iPXE"
    rom[size - 1] = (-sum(rom[:size])) & 0xFF
    assert sum(rom[:size]) & 0xFF == 0
    return bytes(rom)


class InspectRomTests(unittest.TestCase):
    def test_accepts_ipxe_style_rom(self):
        info = pkg.inspect_rom(make_rom(), "synthetic")
        self.assertEqual(info["size"], 0x8000)
        self.assertEqual((info["vendor"], info["device"]), (0x14E4, 0x16A7))
        self.assertEqual(info["pcir"], 0x40)
        self.assertTrue(info["checksum_ok"])

    def test_accepts_stock_class_byte_order(self):
        pkg.inspect_rom(make_rom(cls=b"\x02\x00\x00"))

    def test_accepts_ipxe_0x1c_pcir(self):
        # iPXE ROMs carry a 0x1C-byte PCIR (config/CLP fields after runtime
        # length), unlike the stock Intel ROM's 0x18.
        info = pkg.inspect_rom(make_rom(pcir_len=0x1C))
        self.assertEqual(info["pcir_length"], 0x1C)

    def test_rejects_wrong_device(self):
        with self.assertRaises(ValueError):
            pkg.inspect_rom(make_rom(device=0x1645))

    def _mutated(self, offset, value):
        rom = bytearray(make_rom())
        rom[offset] = value
        rom[-1] = (-sum(rom[:-1])) & 0xFF
        return bytes(rom)

    def test_rejects_non_x86_code_type(self):
        # PCIR at 0x40; code type byte at +0x14 = 0x54.
        with self.assertRaises(ValueError):
            pkg.inspect_rom(self._mutated(0x54, 0x01))

    def test_rejects_missing_last_image_indicator(self):
        # Indicator byte at PCIR+0x15 = 0x55; bit 7 must be set.
        with self.assertRaises(ValueError):
            pkg.inspect_rom(self._mutated(0x55, 0x00))

    def test_rejects_non_ethernet_class(self):
        with self.assertRaises(ValueError):
            pkg.inspect_rom(make_rom(cls=b"\x03\x00\x00"))

    def test_rejects_oversized_rom(self):
        with self.assertRaises(ValueError):
            pkg.inspect_rom(make_rom(size=0x16000))

    def test_rejects_pxe_nbp_image(self):
        # An iPXE .pxe file starts with a far jump to 0x7c0, not 55AA.
        with self.assertRaises(ValueError):
            pkg.inspect_rom(b"\xea\x05\x00\xc0\x07" + b"\x00" * 0x1000)

    def test_rejects_missing_header_pointer(self):
        rom = bytearray(make_rom())
        struct.pack_into("<H", rom, 0x18, 0x0000)
        rom[-1] = (-sum(rom[:-1])) & 0xFF
        with self.assertRaises(ValueError):
            pkg.inspect_rom(bytes(rom))


class BuildPackageTests(unittest.TestCase):
    def test_build_places_rom_and_retargets_copy(self):
        stock = stock_blob()
        stock_img, _ = cpqrom.unpack(stock)
        result = pkg.build_package(stock, make_rom(), ipxe_commit="testcommit")
        img = result["flat"]

        placed = optrom.validate_rom(img[pkg.SLOT:pkg.SLOT + 0x8000])
        self.assertEqual((placed["vendor"], placed["device"]), (0x14E4, 0x16A7))
        self.assertEqual(
            struct.unpack_from("<I", img, optrom.NIC_COPY_SRC_IMM)[0],
            optrom.FLASH_BASE + pkg.SLOT)
        self.assertEqual(
            struct.unpack_from("<I", img, optrom.NIC_COPY_LEN_IMM)[0], 0x8000 // 4)

        # Original ROM untouched; slot tail still blank.
        self.assertEqual(
            img[optrom.NIC_ROM_OFFSET:optrom.NIC_ROM_OFFSET + optrom.NIC_ROM_SIZE],
            stock_img[optrom.NIC_ROM_OFFSET:optrom.NIC_ROM_OFFSET + optrom.NIC_ROM_SIZE])
        self.assertTrue(all(b == 0xFF for b in img[pkg.SLOT + 0x8000:pkg.SLOT_END]))

        ver = result["manifest"]["verification"]
        self.assertEqual(ver["flashtbl_problems"], [])
        self.assertTrue(ver["original_nic_rom_unchanged"])
        self.assertTrue(ver["container_roundtrip"])
        for r in ver["diff_ranges"]:
            for i in range(r["start"], r["end"]):
                self.assertTrue(pkg._allowed(i, 0x8000), hex(i))

        # Container round-trips.
        back, chunks = cpqrom.unpack(result["container"])
        self.assertEqual(back, img)
        self.assertTrue(all(c.crc_ok for c in chunks))

        # Stored DCL chunks must still decode to the modified slices.
        self.assertEqual(result["manifest"]["ipxe"]["commit"], "testcommit")

    def test_rollback_restores_stock_byte_exactly(self):
        stock = stock_blob()
        stock_img, _ = cpqrom.unpack(stock)
        result = pkg.build_package(stock, make_rom())
        img = bytearray(result["flat"])
        optrom.restore_nic_copy(img)
        optrom.restore_slot(img)
        self.assertEqual(bytes(img), stock_img)

    def test_write_package_files_and_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            outdir = os.path.join(td, "pkg")
            manifest = pkg.write_package(
                __import__("pathlib").Path(outdir), stock_blob(), make_rom(),
                ipxe_commit="abc123", rom_source="synthetic.rom")
            for name in ("CPQP2901.92F.ipxe", "ipxe-bios.bin", "ipxe-14e4-16a7.rom",
                         "CPQP2901.92F.stock", "manifest.json", "README.txt",
                         "SHA256SUMS.txt"):
                self.assertTrue(os.path.exists(os.path.join(outdir, name)), name)
            with open(os.path.join(outdir, "manifest.json")) as fh:
                loaded = json.load(fh)
            self.assertEqual(loaded["ipxe"]["commit"], "abc123")
            self.assertEqual(loaded["placement"]["slot_offset"], pkg.SLOT)
            # SHA256SUMS covers every other file in the package.
            with open(os.path.join(outdir, "SHA256SUMS.txt")) as fh:
                lines = [ln.split() for ln in fh.read().splitlines() if ln.strip()]
            self.assertEqual(len(lines), 6)
            self.assertEqual(manifest["outputs_size"]["modified_flat_image"], 0x100000)


if __name__ == "__main__":
    unittest.main()
