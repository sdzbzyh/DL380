"""Regression tests for the flash-table decoder.  Run with:

    python3 -m unittest discover -s tools -v

Every constant asserted here was read out of the stock image by hand; if a
future refactor breaks one of them, the decoder has drifted from the hardware.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import cpqrom
import flashtbl

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROM = os.path.join(HERE, "cp005041", "CPQP2901.92F")


def _image():
    with open(ROM, "rb") as fh:
        blob = fh.read()
    img, _chunks = cpqrom.unpack(blob)
    return img


class TableHeaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.img = _image()

    def test_image_is_a_mebibyte(self):
        self.assertEqual(len(self.img), 0x100000)

    def test_signature_is_present(self):
        # 8 bytes, NUL terminated, at both documented offsets.
        self.assertIn(flashtbl.SIGNATURE, self.img[0xDE10F:0xDE118])
        self.assertIn(flashtbl.SIGNATURE, self.img[0xF4F51:0xF4F5A])

    def test_base_table(self):
        t = flashtbl.parse_table(self.img, 0xDE10F)
        self.assertEqual(t["sig_off"], 0xDE110)
        self.assertEqual(t["entries"], 6)
        self.assertEqual(t["date"], "08/11/1977")
        self.assertEqual(t["ptr"], 0xFFFFE000)
        self.assertEqual(t["ptr_image"], 0xFE000)

    def test_p29_table(self):
        # This one is preceded by the 0xFF that ends the previous jmp.
        t = flashtbl.parse_table(self.img, 0xF4F51)
        self.assertEqual(t["sig_off"], 0xF4F52)
        self.assertEqual(t["entries"], 2)
        self.assertEqual(t["date"], "08/11/1977")
        self.assertEqual(t["ptr"], 0xFFFFE44C)
        self.assertEqual(t["ptr_image"], 0xFE44C)

    def test_rejects_non_table(self):
        with self.assertRaises(ValueError):
            flashtbl.parse_table(self.img, 0x12345)


class DescriptorBlockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.img = _image()
        cls.block = flashtbl.parse_block(cls.img, 0xFE000)

    def test_header(self):
        self.assertEqual(self.block["tag"], 0x0031)
        self.assertEqual(self.block["count"], 20)
        self.assertEqual(self.block["header_len"], 0x12)

    def test_twelve_controller_records(self):
        # A fixed stride does not work here: the records are interleaved with
        # other data, so they are found by their own magic.
        self.assertEqual(len(self.block["records"]), 12)

    def test_first_record_fields(self):
        r = self.block["records"][0]
        self.assertEqual(r["offset"], 0xFE030)
        self.assertEqual(r["length"], 0x20)
        self.assertEqual((r["vendor"], r["device"]), (0x0E11, 0xB203))
        self.assertEqual(r["reg"], 0x28)
        self.assertEqual(r["value"], 0xD0)
        self.assertEqual(r["count"], 0x4F)

    def test_second_record_differs_only_in_value(self):
        a, b = self.block["records"][0], self.block["records"][1]
        self.assertEqual(b["offset"], 0xFE04E)
        self.assertEqual(a["reg"], b["reg"])
        self.assertEqual(a["value"], 0xD0)
        self.assertEqual(b["value"], 0xDC)

    def test_all_records_target_the_same_controller(self):
        for r in self.block["records"]:
            self.assertEqual((r["vendor"], r["device"]), (0x0E11, 0xB203))
            self.assertEqual(r["reg"], 0x28)

    def test_values_are_only_the_two_unlock_codes(self):
        self.assertEqual({r["value"] for r in self.block["records"]},
                         {0xD0, 0xDC})


class UnlockTests(unittest.TestCase):
    def test_sequence_is_d0_then_dc(self):
        img = _image()
        seq = flashtbl.unlock_sequence(img)
        self.assertEqual(seq, [(0x0E11, 0xB203, 0x28, 0xD0),
                               (0x0E11, 0xB203, 0x28, 0xDC)])

    def test_duplicates_are_removed(self):
        # Both tables point into the same descriptor area, so the raw record
        # list has repeats; the sequence must not.
        img = _image()
        seq = flashtbl.unlock_sequence(img)
        self.assertEqual(len(seq), len(set(seq)))


class VerifyTests(unittest.TestCase):
    def test_stock_image_is_clean(self):
        self.assertEqual(flashtbl.verify_image(_image()), [])

    def test_detects_broken_signature(self):
        img = bytearray(_image())
        img[0xFFFEA:0xFFFF0] = b"XXXXXX"
        problems = flashtbl.verify_image(bytes(img))
        self.assertTrue(any("COMPAQ" in p for p in problems))

    def test_detects_broken_reset_vector(self):
        img = bytearray(_image())
        img[0xFFFF0] = 0x90
        problems = flashtbl.verify_image(bytes(img))
        self.assertTrue(any("reset vector" in p for p in problems))

    def test_detects_missing_flash_table(self):
        img = bytearray(_image())
        img[0xDE110:0xDE118] = b"\x00" * 8
        problems = flashtbl.verify_image(bytes(img))
        self.assertTrue(any("CPQFLSH" in p for p in problems))

    def test_detects_wrong_size(self):
        self.assertTrue(flashtbl.verify_image(b"\xff" * 0x800))

    def test_plan_mentions_the_unlock(self):
        plan = "\n".join(flashtbl.plan_flash(_image()))
        self.assertIn("0e11:b203", plan)
        self.assertIn("0x28", plan)


if __name__ == "__main__":
    unittest.main()
