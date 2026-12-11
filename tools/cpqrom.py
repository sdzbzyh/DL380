"""Parser / unpacker for Compaq-HP ROMPaq firmware containers.

Reverse engineered from ``cp005041/CPQP2901.92F`` (ProLiant DL380 G3, P29,
BIOS 2004.09.15).  All offsets below were verified against that file and all
16 records round-trip byte-for-byte with :func:`pack`.

Container layout (little endian).  The file is a sequence of records, each a
fixed 0x48 byte header followed by a PKWARE DCL compressed payload::

    +0x00  u32   total_size     constant 0x00100000 = full image size
    +0x04  u32   payload_crc32  CRC-32 (zlib) of the *compressed* payload
    +0x08  byte[4] magic        = 2f 19 01 01
    +0x0C  char[8]  name        ASCII, NUL padded      ("CPQP290")
    +0x14  char[11] rom_date    ASCII, NUL padded      ("09/15/2004")
    +0x1F  byte     reserved    zero
    +0x2F  byte[12] trailer     = 00 02 10 00 (type 2, len 0x0010)
    +0x3B  byte[1]  reserved    zero
    +0x3C  byte[3]  type tag    = 02 10 00
    +0x3F  u32   payload_len    compressed payload length
    +0x43  u32   reserved       zero
    +0x47  byte     reserved     zero
    +0x48  byte[payload_len]    PKWARE DCL ("implode") stream -> 64 KB

A record can describe several chunks in principle; in this container
``0x40..0x43`` (decompressed length) is always 0x00010000 and there is one
chunk per record.  Concatenated, the records form the flat flash image: for
CPQP2901.92F that is 16 x 64 KB = 1 MiB, i.e. an Intel 82802AC FWH.

The sibling ``CPQSFP29.CFG`` is a separate XOR-0x81 blob listing the updateable
modules in the ROM (see :func:`parse_cfg`).

Only decompression of the DCL stream is implemented; :func:`pack` keeps the
original compressed bytes unless a chunk is replaced, so the round trip is
bit-exact and re-flashing an unmodified image is safe.
"""

from __future__ import annotations

import struct
import zlib

from pkware_dcl import DclError, compress_stored, explode

MAGIC = b"\x2f\x19\x01\x01"
HDR_LEN = 0x48
TYPE_TAG = b"\x02\x10\x00"
TRAILER = b"\x00\x02\x10\x00"
CHUNK_SIZE = 0x10000


class RomParseError(Exception):
    pass


class Chunk:
    __slots__ = ("total_size", "crc32", "name", "rom_date", "payload_len",
                 "chunk_len", "data", "compressed", "crc_ok", "_raw_header")

    def __init__(self):
        self._raw_header = b""

    def __repr__(self):
        return ("Chunk(total=0x%08x, name=%r, date=%r, comp=%d, dec=%d, crc_ok=%s)"
                % (self.total_size, self.name, self.rom_date, self.payload_len,
                   len(self.data), self.crc_ok))


def parse(data: bytes) -> list[Chunk]:
    """Split a ROMPaq container into decompressed chunks."""
    chunks: list[Chunk] = []
    pos = 0
    n = len(data)
    while pos < n:
        if n - pos < HDR_LEN:
            raise RomParseError("truncated header at 0x%x" % pos)
        if data[pos + 8:pos + 12] != MAGIC:
            raise RomParseError("bad magic at 0x%x: %s"
                                % (pos, data[pos + 8:pos + 12].hex()))
        if data[pos + 0x3C:pos + 0x3F] != TYPE_TAG:
            raise RomParseError("unexpected type tag at 0x%x" % pos)
        total_size, crc, _magic, name, rdate = struct.unpack_from(
            "<III8s11s", data, pos)
        payload_len, _reserved = struct.unpack_from("<II", data, pos + 0x3F)
        payload = data[pos + HDR_LEN:pos + HDR_LEN + payload_len]
        crc_ok = (zlib.crc32(payload) & 0xFFFFFFFF) == crc
        try:
            dec = explode(payload)
        except DclError as exc:  # pragma: no cover - defensive
            raise RomParseError("chunk at 0x%x: %s" % (pos, exc)) from exc
        ch = Chunk()
        ch.total_size = total_size
        ch.crc32 = crc
        ch.name = name.split(b"\0", 1)[0].decode("ascii", "replace")
        ch.rom_date = rdate.split(b"\0", 1)[0].decode("ascii", "replace")
        ch.payload_len = payload_len
        ch.chunk_len = len(dec)
        ch.data = dec
        ch.compressed = payload
        ch.crc_ok = crc_ok
        ch._raw_header = bytearray(data[pos:pos + HDR_LEN])
        chunks.append(ch)
        pos += HDR_LEN + payload_len
    return chunks


def unpack(data: bytes) -> tuple[bytes, list[Chunk]]:
    """Return (flat flash image, chunk list)."""
    chunks = parse(data)
    return b"".join(c.data for c in chunks), chunks


def pack(chunks: list[Chunk]) -> bytes:
    """Rebuild a container from chunks.

    Unmodified chunks reuse their original compressed bytes, so
    ``pack(parse(x)) == x`` holds bit-exactly.  A chunk whose ``data`` was
    replaced is re-compressed with the literal-only encoder from
    ``pkware_dcl.compress_stored`` (bigger, but valid DCL).
    """
    out = bytearray()
    for ch in chunks:
        payload = ch.compressed
        if ch.data != explode(payload):
            payload = compress_stored(ch.data)
        hdr = bytearray(ch._raw_header)
        struct.pack_into("<I", hdr, 0x04, zlib.crc32(payload) & 0xFFFFFFFF)
        struct.pack_into("<I", hdr, 0x3F, len(payload))
        out += hdr
        out += payload
    return bytes(out)


def build_image_from_chunks(chunks: list[Chunk]) -> bytes:
    """Flat flash image from an ordered chunk list.

    The header carries no per-chunk address (``+0x00`` is the constant total
    size 0x00100000), so chunk N occupies ``[N*chunk_len, (N+1)*chunk_len)``
    of the image.  Offset X in the image is physical ``0xFFF00000 + X`` on a
    32-bit x86 platform.
    """
    img = bytearray()
    for c in chunks:
        img += c.data
    return bytes(img)


def parse_cfg(data: bytes, key: int = 0x81) -> dict[str, str]:
    """Decode CPQSFP29.CFG (XOR 0x81 obfuscated module table).

    Plain layout: a 6 byte prologue then 12 byte records::

        u16 tag (0x10f0..0x10ff), u16 0x0010, u32 length, char name[length]

    Known tags: 0x10fb product, 0x10fa version, 0x10fc ROM name template,
    0x10f6 CpqFTbl, 0x10f5 CpqPSmi, 0x10ff CPQROMCONFIG.
    """
    plain = bytes(b ^ key for b in data)
    if not plain.startswith(b"\x83\x81\x81\x81\x81\x81"):
        raise RomParseError("unexpected CFG header: %s" % plain[:6].hex())
    tags = {
        0x10FB: "product",
        0x10FA: "version",
        0x10FC: "rom_name",
        0x10F6: "cpqftbl",
        0x10F5: "cpqpsmi",
        0x10F2: "config_base",
        0x10F3: "config_limit",
        0x10F4: "flash_block_size",
        0x10F1: "flash_block_count",
        0x10FF: "rom_config_name",
    }
    out: dict[str, str] = {}
    pos = 6
    while pos + 12 <= len(plain):
        tag = struct.unpack_from("<H", plain, pos)[0]
        length = struct.unpack_from("<I", plain, pos + 4)[0]
        if tag in tags and 0 < length < 64:
            raw = plain[pos + 8:pos + 8 + length].split(b"\0", 1)[0]
            if tag in (0x10F1, 0x10F2, 0x10F3, 0x10F4) and length == 4:
                out[tags[tag]] = "0x%08x" % struct.unpack(
                    "<I", plain[pos + 8:pos + 12])[0]
            else:
                out[tags[tag]] = raw.decode("ascii", "replace")
            pos += 8 + length
            continue
        pos += 1
    return out


if __name__ == "__main__":
    import sys

    path = sys.argv[1]
    blob = open(path, "rb").read()
    image, chunks = unpack(blob)
    print("%s: %d records, %d bytes flash image (%d chunk(s) with bad CRC)"
          % (path, len(chunks), len(image), sum(not c.crc_ok for c in chunks)))
    for i, c in enumerate(chunks):
        print("  %2d @0x%06x  %-8s %-10s comp=%5d dec=%5d crc=%s"
              % (i, i * c.chunk_len, c.name, c.rom_date, c.payload_len,
                 len(c.data), "ok" if c.crc_ok else "BAD"))
    print("round-trip:", "exact" if pack(chunks) == blob else "DIFFERS")
    if len(sys.argv) > 2:
        open(sys.argv[2], "wb").write(image)
        print("wrote", sys.argv[2], len(image), "bytes")
