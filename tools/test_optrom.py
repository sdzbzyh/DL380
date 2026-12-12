"""Tests for the option-ROM placement machinery.  Run with:

    python3 -m unittest discover -s tools -v

The synthetic ROMs here are built in memory; nothing is written to a real image.
"""

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import cpqrom
import optrom

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROM = os.path.join(HERE, "cp005041", "CPQP2901.92F")


def stock_image():
    with open(ROM, "rb") as fh:
        blob = fh.read()
    img, _ = cpqrom.unpack(blob)
    return img


def make_rom(size=0x8000, vendor=0x14E4, device=0x16A7, cls=b"\x02\x00\x00",
             tag=b"TEST"):
    """Build a synthetic option ROM that passes validate_rom."""
    rom = bytearray(size)
    rom[0:2] = b"\x55\xaa"
    rom[2] = size // 512
    rom[4:12] = bytes.fromhex("03000000c000c000")
    rom[0x40:0x44] = b"PCIR"
    struct.pack_into("<HH", rom, 0x44, vendor, device)
    struct.pack_into("<H", rom, 0x4A, 0x18)          # data-structure length
    rom[0x4D:0x50] = cls
    struct.pack_into("<H", rom, 0x50, size // 512)   # image length
    struct.pack_into("<H", rom, 0x54, 0x8000)        # indicator
    rom[0x60:0x60 + len(tag)] = tag
    rom[size - 1] = 0
    rom[size - 1] = (-sum(rom[:size])) & 0xFF
    assert sum(rom[:size]) & 0xFF == 0
    return bytes(rom)


class ValidateTests(unittest.TestCase):
    def test_accepts_a_well_formed_rom(self):
        info = optrom.validate_rom(make_rom())
        self.assertEqual(info["size"], 0x8000)
        self.assertEqual((info["vendor"], info["device"]), (0x14E4, 0x16A7))
        self.assertEqual(info["class"], b"\x02\x00\x00")

    def test_rejects_missing_signature(self):
        rom = bytearray(make_rom())
        rom[0:2] = b"\x00\x00"
        with self.assertRaises(ValueError):
            optrom.validate_rom(bytes(rom))

    def test_rejects_bad_checksum(self):
        rom = bytearray(make_rom())
        rom[0x10] ^= 0xFF
        with self.assertRaises(ValueError):
            optrom.validate_rom(bytes(rom))

    def test_rejects_oversized_header(self):
        rom = make_rom(0x8000)
        with self.assertRaises(ValueError):
            optrom.validate_rom(rom[:0x1000])

    def test_rejects_tiny_image(self):
        with self.assertRaises(ValueError):
            optrom.validate_rom(b"\x55\xaa" + b"\x00" * 10)

    def test_skips_the_stray_pcir(self):
        # The stock NIC ROM carries a bogus PCIR at 0x32 and the real one at
        # 0x40.  The bogus one has length 0x008D, not 0x18.
        img = stock_image()
        info = optrom.validate_rom(img[0x7A000:0x7A000 + optrom.NIC_ROM_SIZE])
        self.assertEqual(info["pcir"], 0x40)
        self.assertEqual((info["vendor"], info["device"]), (0x14E4, 0x16A7))

    def test_real_roms_in_the_image(self):
        img = stock_image()
        for off, size, vendor, device, _what in optrom.SHIPPED_ROMS:
            if vendor is None:
                continue
            info = optrom.validate_rom(img[off:off + size])
            self.assertEqual((info["vendor"], info["device"]), (vendor, device))


class SlotTests(unittest.TestCase):
    def test_the_86k_hole_is_found(self):
        img = stock_image()
        slots = optrom.find_slots(img, min_size=0x8000)
        self.assertIn((0x224F8, 0x15B08), slots)

    def test_the_ram_shadow_area_is_not_offered(self):
        # 0x30000..0x37FFF is blank FF but it is a shadow-copy *destination*,
        # never a source, so a ROM there would never be read.
        img = stock_image()
        slots = optrom.find_slots(img, min_size=0x1000)
        for start, length in slots:
            # The 86 KB hole ends *exactly* at 0x38000, which is fine.
            self.assertFalse(start < 0x38000 < start + length,
                             f"slot {start:#x}+{length:#x} overlaps 0x38000")

    def test_place_requires_a_blank_slot(self):
        img = bytearray(stock_image())
        with self.assertRaises(ValueError):
            optrom.place_rom(img, make_rom(), 0x7A000)   # occupied

    def test_place_is_bounded(self):
        img = bytearray(stock_image())
        with self.assertRaises(ValueError):
            optrom.place_rom(img, make_rom(), 0xFFFF0)


class RetargetTests(unittest.TestCase):
    def test_stock_bytes(self):
        img = stock_image()
        self.assertEqual(img[0xDCBE9:0xDCBF7].hex(),
                         "66be00a0f7ff66b900400000fc67")

    def test_retarget_writes_both_immediates(self):
        img = bytearray(stock_image())
        optrom.retarget_nic_copy(img, 0x224F8, 0x8000)
        self.assertEqual(img[0xDCBE9:0xDCBEB], b"\x66\xbe")
        self.assertEqual(struct.unpack_from("<I", img, 0xDCBEB)[0], 0xFFF224F8)
        self.assertEqual(struct.unpack_from("<I", img, 0xDCBF1)[0], 0x8000 // 4)

    def test_length_must_be_dword_aligned(self):
        img = bytearray(stock_image())
        with self.assertRaises(ValueError):
            optrom.retarget_nic_copy(img, 0x224F8, 0x8002)

    def test_refuses_a_moved_site(self):
        img = bytearray(stock_image())
        img[0xDCBE9] = 0x90
        with self.assertRaises(ValueError):
            optrom.retarget_nic_copy(img, 0x224F8, 0x8000)


class RoundTripTests(unittest.TestCase):
    def test_place_and_restore_is_byte_exact(self):
        stock = stock_image()
        img = bytearray(stock)
        rom = make_rom()
        info = optrom.validate_rom(rom)
        optrom.place_rom(img, rom, optrom.DEFAULT_SLOT)
        optrom.retarget_nic_copy(img, optrom.DEFAULT_SLOT, info["size"])

        changed = [i for i in range(len(img)) if img[i] != stock[i]]
        # The ROM itself, plus the bytes of the two immediates that actually
        # differ: 0x00A0F7FF -> 0xF224F8FF and 0x00004000 -> 0x00002000, which
        # share one byte, so four bytes move rather than eight.
        self.assertEqual(min(changed), optrom.DEFAULT_SLOT)
        self.assertEqual(max(changed), 0xDCBF2)
        self.assertEqual(len([i for i in changed if i < 0x224F8 + 0x8000]),
                         len(rom))

        optrom.restore_nic_copy(img)
        optrom.restore_slot(img)
        self.assertEqual(bytes(img), stock)

    def test_the_restored_image_still_passes_the_flash_checks(self):
        import flashtbl
        stock = stock_image()
        img = bytearray(stock)
        rom = make_rom()
        optrom.place_rom(img, rom, optrom.DEFAULT_SLOT)
        optrom.retarget_nic_copy(img, optrom.DEFAULT_SLOT, len(rom))
        self.assertEqual(flashtbl.verify_image(bytes(img)), [])


if __name__ == "__main__":
    unittest.main()
