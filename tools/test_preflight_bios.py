"""Tests for tools/preflight_bios.py.

    python3 -m unittest discover -s tools -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import cpqrom
import optrom
import preflight_bios

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def stock_image():
    data = open(os.path.join(HERE, "cp005041", "CPQP2901.92F"), "rb").read()
    img, _ = cpqrom.unpack(data)
    return img


class PreflightTests(unittest.TestCase):
    def test_stock_image_passes(self):
        rows = preflight_bios.check_image(stock_image())
        failed = [r for r in rows if not r[1]]
        self.assertEqual(failed, [], failed)

    def test_container_input_is_accepted(self):
        data = open(os.path.join(HERE, "cp005041", "CPQP2901.92F"), "rb").read()
        img = preflight_bios.load_image(data)
        self.assertEqual(len(img), 0x100000)

    def test_rejects_garbage(self):
        with self.assertRaises(ValueError):
            preflight_bios.load_image(b"not a bios")

    def test_detects_nonblank_hole(self):
        img = bytearray(stock_image())
        img[optrom.DEFAULT_SLOT] = 0x00
        rows = dict((n, ok) for n, ok, _d in
                    preflight_bios.check_image(bytes(img)))
        self.assertFalse(rows["free hole is blank (0xFF)"])

    def test_detects_retargeted_copy(self):
        img = bytearray(stock_image())
        optrom.retarget_nic_copy(img, optrom.DEFAULT_SLOT, 0x8000)
        rows = dict((n, ok) for n, ok, _d in
                    preflight_bios.check_image(bytes(img)))
        self.assertFalse(rows["NIC copy site has stock immediates"])

    def test_detects_altered_stock_pxe(self):
        img = bytearray(stock_image())
        img[optrom.NIC_ROM_OFFSET + 0x100] ^= 0xFF
        rows = dict((n, ok) for n, ok, _d in
                    preflight_bios.check_image(bytes(img)))
        self.assertFalse(rows["stock PXE ROM byte-identical"])


if __name__ == "__main__":
    unittest.main()
