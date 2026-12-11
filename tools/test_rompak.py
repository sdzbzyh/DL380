"""Regression tests for the ROMPaq tooling.  Run with:

    python3 -m unittest discover -s tools -v
"""

import hashlib
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import cpqrom
import pkware_dcl

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROM = os.path.join(HERE, "cp005041", "CPQP2901.92F")
CFG = os.path.join(HERE, "cp005041", "CPQSFP29.CFG")
ILO = os.path.join(HERE, "cp023366", "ilo196.bin")

ROM_SHA256 = "19b397e226b08f85bd1afce2c68aab61cbc3ec1aa8b8cac096bee327be28e75c"
IMG_SHA256 = "88189508809a57c9fbc50afe13c7646f55fd6ea7298cbe0510df2737cec73314"
ILO_SHA256 = "73fd00927b03c7dfdf91d4c7be2a6b0d2e8fa22a1944f3168ea7442940fbd062"


def _read(path):
    with open(path, "rb") as fh:
        return fh.read()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


class DclRoundTrip(unittest.TestCase):
    def test_stored_encoder_roundtrip(self):
        cases = [b"", b"A", b"hello world" * 100, bytes(range(256)) * 4,
                 b"\x00" * 1000, b"\xff" * 4096]
        for case in cases:
            with self.subTest(size=len(case)):
                self.assertEqual(pkware_dcl.explode(
                    pkware_dcl.compress_stored(case)), case)

    def test_consume_reports_length(self):
        blob = pkware_dcl.compress_stored(b"abc" * 100)
        out, used = pkware_dcl.consume(blob)
        self.assertEqual(out, b"abc" * 100)
        self.assertEqual(used, len(blob))


@unittest.skipUnless(os.path.exists(ROM), "sample ROM not present")
class RompaqContainer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blob = _read(ROM)
        cls.image, cls.chunks = cpqrom.unpack(cls.blob)

    def test_source_checksum(self):
        self.assertEqual(sha256(self.blob), ROM_SHA256)

    def test_container_geometry(self):
        self.assertEqual(len(self.chunks), 16)
        self.assertTrue(all(c.name == "CPQP290" for c in self.chunks))
        self.assertTrue(all(c.rom_date == "09/15/2004" for c in self.chunks))
        self.assertTrue(all(len(c.data) == 0x10000 for c in self.chunks))
        self.assertTrue(all(c.crc_ok for c in self.chunks))

    def test_unpacked_image(self):
        self.assertEqual(len(self.image), 0x100000)
        self.assertEqual(sha256(self.image), IMG_SHA256)

    def test_known_image_content(self):
        # FAT12 virtual install disk seen through the ROM window at 0xE0000
        self.assertEqual(self.image[0xE0000:0xE0008], b"\xeb\x08COMPAQ")
        # BIOS footer
        self.assertIn(b"09/15/2004PCI01NVRM", self.image[0xDFFCA:0xE0010])
        # 8086 reset vector: far jump into the 0xF0000 BIOS segment
        self.assertEqual(self.image[0xFFFF0:0xFFFF5], b"\xea\x00\x50\x00\xf0")
        # PCI IRQ routing strings
        self.assertIn(b"Intel(R) Xeon(TM) ", self.image)

    def test_exact_roundtrip(self):
        self.assertEqual(cpqrom.pack(self.chunks), self.blob)

    def test_modify_repack(self):
        chunks = cpqrom.parse(self.blob)
        patched = bytearray(chunks[3].data)
        patched[0x1234] ^= 0xFF
        chunks[3].data = bytes(patched)
        new_blob = cpqrom.pack(chunks)
        new_image, new_chunks = cpqrom.unpack(new_blob)
        expected = (self.image[:3 * 0x10000] + bytes(patched)
                    + self.image[4 * 0x10000:])
        self.assertEqual(new_image, expected)
        self.assertTrue(all(c.crc_ok for c in new_chunks))
        # untouched chunks keep their original compressed bytes
        self.assertEqual(new_chunks[0].compressed, self.blob[0x48:0x231])

    def test_cfg(self):
        cfg = cpqrom.parse_cfg(_read(CFG))
        self.assertEqual(cfg["product"], "HP ProLiant DL380 G3")
        self.assertEqual(cfg["version"], "P29")
        self.assertEqual(cfg["flash_block_size"], "0x00000010")
        self.assertEqual(cfg["flash_block_count"], "0x0000000f")


@unittest.skipUnless(os.path.exists(ILO), "sample iLO image not present")
class IloImage(unittest.TestCase):
    def test_checksum_and_headers(self):
        import ilo_image

        with open(ILO, "rb") as fh:
            blob = fh.read()
        self.assertEqual(sha256(blob), ILO_SHA256)
        headers = ilo_image.find_headers(blob)
        self.assertEqual([h.offset for h in headers], [0x10000, 0x30000])
        self.assertTrue(all(h.role == 0x00034464 for h in headers))
        # the image is signed/encrypted apart from the plaintext boot block
        self.assertIn(b"Image validated", blob[:0x10000])
        self.assertIn(b"ThreadX NEC V850", blob[:0x10000])


if __name__ == "__main__":
    unittest.main(verbosity=2)
