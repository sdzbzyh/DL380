"""Tests for the FAT12 reader/writer used to build the flash floppy image.

The regression that motivated these tests: ``write_file`` used to search for a
free root-directory slot by walking ``entries()``, which stops at the 0x00
end-of-directory marker.  On a freshly formatted (empty) volume there is no
entry to find, so building a bootable flash disk died with ``StopIteration``.
"""

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fat12

SECTORS = 2880
BPS = 512
SPF = 9
ROOT_ENTRIES = 224


def blank_floppy(label: str = "TESTDISK") -> bytes:
    """Build a genuine FAT12 1.44 MB image with an empty root directory."""
    bs = bytearray(BPS)
    bs[0:3] = b"\xeb\x3c\x90"
    bs[3:11] = b"MSDOS5.0"
    struct.pack_into("<H", bs, 11, BPS)
    bs[13] = 1                      # sectors per cluster
    struct.pack_into("<H", bs, 14, 1)   # reserved sectors
    bs[16] = 2                      # number of FATs
    struct.pack_into("<H", bs, 17, ROOT_ENTRIES)
    struct.pack_into("<H", bs, 19, SECTORS)
    bs[21] = 0xF0
    struct.pack_into("<H", bs, 22, SPF)
    struct.pack_into("<H", bs, 24, 18)
    struct.pack_into("<H", bs, 26, 2)
    struct.pack_into("<I", bs, 28, 0)
    struct.pack_into("<H", bs, 510, 0xAA55)

    img = bytearray(SECTORS * BPS)
    img[0:BPS] = bs
    fat_off = BPS
    for f in range(2):
        o = fat_off + f * SPF * BPS
        img[o] = 0xF0
        img[o + 1] = 0xFF
        img[o + 2] = 0xFF
    root_off = (1 + 2 * SPF) * BPS
    entry = bytearray(32)
    entry[0:11] = label.ljust(11)[:11].encode("latin-1")
    entry[11] = 0x08                # volume label
    img[root_off:root_off + 32] = entry
    return bytes(img)


class TestBootSector(unittest.TestCase):
    def test_blank_floppy_is_bootable(self):
        img = blank_floppy()
        self.assertEqual(len(img), 1474560)
        self.assertEqual(img[510:512], b"\x55\xaa")


class TestWriteFile(unittest.TestCase):
    def setUp(self):
        self.vol = fat12.Volume(blank_floppy())

    def test_write_into_empty_root(self):
        """Regression: an empty root directory must still accept a file."""
        n = self.vol.write_file("PAYLOAD.BIN", b"hello")
        self.assertEqual(n, 2)      # first data cluster
        self.assertEqual(self.vol.read_file("PAYLOAD", "BIN"), b"hello")

    def test_read_back_roundtrip(self):
        data = bytes(range(256)) * 40          # ~10 KB, spans clusters
        self.vol.write_file("BIG.BIN", data)
        self.assertEqual(self.vol.read_file("BIG", "BIN"), data)

    def test_multiple_files_keep_distinct_names(self):
        names = ["A.TXT", "B.TXT", "CPQP2901.92F", "SHA256.TXT"]
        for i, nm in enumerate(names):
            self.vol.write_file(nm, b"payload-%d" % i)
        for i, nm in enumerate(names):
            stem, _, ext = nm.partition(".")
            self.assertEqual(self.vol.read_file(stem, ext), b"payload-%d" % i)
        self.assertEqual(len(self.vol.listdir()), len(names) + 1)   # + label

    def test_overwrite_reuses_entry(self):
        self.vol.write_file("X.BIN", b"one")
        first = self.vol.free_root_slot()
        self.vol.write_file("X.BIN", b"two")
        self.assertEqual(self.vol.read_file("X", "BIN"), b"two")
        self.assertEqual(len(self.vol.listdir()), 2)   # label + X.BIN
        self.assertEqual(self.vol.free_root_slot(), first)

    def test_slots_fill_in_order(self):
        # The volume label sits at slot 0, so files start at slot 1.
        self.assertEqual(self.vol.free_root_slot(), 1)
        self.vol.write_file("ONE.BIN", b"1")
        self.assertEqual(self.vol.free_root_slot(), 2)

    def test_delete_then_reuse(self):
        self.vol.write_file("GONE.BIN", b"bye")
        self.assertTrue(self.vol.delete("GONE.BIN"))
        self.assertEqual(self.vol.free_root_slot(), 1)
        self.assertFalse(self.vol.delete("GONE.BIN"))

    def test_missing_file_raises(self):
        with self.assertRaises(fat12.FatError):
            self.vol.read_file("NOPE", "BIN")

    def test_image_survives_reparse(self):
        self.vol.write_file("KEEP.BIN", b"persist")
        again = fat12.Volume(self.vol.to_bytes())
        self.assertEqual(again.read_file("KEEP", "BIN"), b"persist")


class TestFreeRootSlot(unittest.TestCase):
    def test_full_root_raises(self):
        vol = fat12.Volume(blank_floppy())
        # Mark every slot used without writing payloads.
        for i in range(ROOT_ENTRIES):
            off = vol.root_off + i * 32
            vol.data[off:off + 11] = b"F%010d" % i
        with self.assertRaises(fat12.FatError):
            vol.free_root_slot()


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestMkflash(unittest.TestCase):
    """The flasher argument is a path, not literal text (regression)."""

    def setUp(self):
        import tempfile, os
        self.tmp = tempfile.mkdtemp()
        self.floppy = os.path.join(self.tmp, "fd.img")
        with open(self.floppy, "wb") as fh:
            fh.write(blank_floppy())
        self.payload = os.path.join(self.tmp, "P.BIN")
        with open(self.payload, "wb") as fh:
            fh.write(b"payload-bytes" * 100)
        self.out = os.path.join(self.tmp, "out.img")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp)

    def _build(self, flasher):
        import mkflash
        mkflash.build(self.floppy, [("P.BIN", self.payload)], flasher, self.out)
        return fat12.Volume(open(self.out, "rb").read())

    def test_flasher_copied_from_file(self):
        import os
        src = os.path.join(self.tmp, "MYFLASH.BAT")
        with open(src, "wb") as fh:
            fh.write(b"ECHO real body\r\n")
        vol = self._build(src)
        self.assertEqual(vol.read_file("MYFLASH", "BAT"),
                         b"ECHO real body\r\n")

    def test_flasher_path_is_not_written_verbatim(self):
        """The old code stored the *path string* as the file's contents."""
        import os
        src = os.path.join(self.tmp, "ABS.BAT")
        with open(src, "wb") as fh:
            fh.write(b"X\r\n")
        vol = self._build(src)
        self.assertNotIn(src.encode(), vol.read_file("ABS", "BAT"))

    def test_inline_flasher_text_is_accepted(self):
        vol = self._build("CPQP2901 /ALL")
        body = vol.read_file("FLASH", "BAT")
        self.assertIn(b"CPQP2901 /ALL", body)

    def test_output_is_one_floppy_and_payload_intact(self):
        vol = self._build("X.BAT")
        self.assertEqual(vol.read_file("P", "BIN"), b"payload-bytes" * 100)
        self.assertEqual(len(vol.to_bytes()), 1474560)
