"""Sanity checks for the shipped DOS reader binary (tools/BIOSDUMP.COM).

The behavioural test lives in tools/emulate_dosreader.py (needs the
unicorn engine, so it is not part of the unittest run); here we pin
the binary's identity so a stale/wrong build cannot be shipped by
accident.

    python3 -m unittest discover -s tools -v
"""

import hashlib
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
COM = os.path.join(HERE, "BIOSDUMP.COM")
EXPECTED_SHA256 = "ef2b6f6bc95473fa4c9cf90993d0e26f2865de358f98c40fd74156d1a8dd8036"


class DosReaderBinaryTests(unittest.TestCase):
    def test_binary_identity(self):
        data = open(COM, "rb").read()
        self.assertEqual(hashlib.sha256(data).hexdigest(), EXPECTED_SHA256)

    def test_binary_shape(self):
        data = open(COM, "rb").read()
        # .COM starts at offset 0x100 in its segment: first instruction
        # is `mov %cs,%ax` (8C C8).
        self.assertEqual(data[:2], b"\x8c\xc8")
        self.assertIn(b"BIOSDUMP.BIN", data)
        # FWH window immediate 0xFFF00000 little-endian appears in the
        # protected-mode copy (addl $0xFFF00000, %esi).
        self.assertIn(b"\x00\x00\xf0\xff", data)
        # 1 MiB total range compare constant.
        self.assertIn(b"\x00\x00\x10\x00", data)


if __name__ == "__main__":
    unittest.main()
