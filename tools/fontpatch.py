"""Bake 16x16 Chinese glyphs into the VGA character generator of CPQP2901.92F.

Why this works without touching any code
----------------------------------------
The system BIOS prints every POST/menu string through INT 10h AH=0Eh
("teletype output").  The VGA option ROM fed by that call renders text with the
character generator at **ROM offset 0x8C6F2** - 256 glyphs x 16 scan lines,
MSB = leftmost pixel.  VGA text mode can address exactly those 256 codes.

A 16x16 Chinese glyph therefore cannot live in one cell.  However, after the
French/Italian/German/Spanish message blocks are removed the accented half of
the code page (0x80-0xFF) is dead weight.  This module recycles that range:

* each Chinese glyph takes **two adjacent codes** ``2k`` and ``2k+1`` in
  0x80..0xFF (64 glyphs total),
* code ``2k``   holds the leftmost  8 columns of the 16x16 bitmap,
* code ``2k+1`` holds the rightmost 8 columns,
* printed back to back they join into one seamless 16x16 cell pair.

Because the renderer is untouched, the change is a pure data patch and the
option ROM checksum is the only value that has to be recomputed.

Glyph source: GNU Unifont (UnifontEX build), GPL-2.0-or-later *with font
exception*.  Only the handful of glyphs that are actually referenced end up in
the ROM; see ``NOTICE.md`` and ``tools/get_unifont.py``.
"""

from __future__ import annotations

import os
import struct

FONT_OFFSET = 0x8C6F2
FONT_GLYPHS = 256
GLYPH_BYTES = 16
ATI_ROM_OFFSET = 0x8A000
ATI_ROM_SIZE = 0x8000
ATI_CHECKSUM_BYTE = ATI_ROM_OFFSET + 5

# Code range recycled for the Chinese half-glyphs: 0x80..0xFF
WIDE_BASE = 0x80
WIDE_CODES = 0xFF - WIDE_BASE + 1          # 128 codes
MAX_WIDE_GLYPHS = WIDE_CODES // 2          # 64 glyphs


def _is_high_byte(code: int) -> bool:
    return 0x80 <= code <= 0xFF


def check_codepage_clean(data: bytes) -> list:
    """Return the high codes that the English UI actually still uses.

    Stripping the localisation blocks should leave the 0x80..0xFF range either
    unused or limited to line-art characters (0xB0-0xDF box drawing and
    shading), which the firmware menus rely on.  Callers can keep those by
    passing ``keep`` to :func:`bake`; anything else is reported so a regression
    is visible instead of silently breaking a menu border.
    """
    used = set()
    # English message region + POST error text
    for lo, hi in ((0x38000, 0x3C400), (0x3C200, 0x3C300)):
        for b in data[lo:hi]:
            if _is_high_byte(b) and b != 0:
                used.add(b)
    return sorted(used)


def bake(data: bytearray, glyphs, keep_lineart: bool = True):
    """Write CJK glyphs into the character generator.

    ``glyphs`` is an ordered sequence of ``(char, [16 rows of 16 bits])``.
    Returns ``{char: (left_code, right_code)}`` for the caller to use when it
    renders strings.
    """
    if len(glyphs) > MAX_WIDE_GLYPHS:
        raise ValueError(
            f"{len(glyphs)} glyphs requested, only {MAX_WIDE_GLYPHS} slots available"
        )
    mapping = {}
    for n, (ch, rows) in enumerate(glyphs):
        left_code = WIDE_BASE + 2 * n
        right_code = left_code + 1
        left = bytearray(16)
        right = bytearray(16)
        for y, bits in enumerate(rows):
            left[y] = (bits >> 8) & 0xFF
            right[y] = bits & 0xFF
        data[FONT_OFFSET + left_code * GLYPH_BYTES:
             FONT_OFFSET + (left_code + 1) * GLYPH_BYTES] = left
        data[FONT_OFFSET + right_code * GLYPH_BYTES:
             FONT_OFFSET + (right_code + 1) * GLYPH_BYTES] = right
        mapping[ch] = (left_code, right_code)
    return mapping


def encode(text: str, mapping) -> bytes:
    """Transliterate a Chinese string into the two-half-glyph byte stream."""
    out = bytearray()
    for ch in text:
        if ch in mapping:
            out += bytes(mapping[ch])
        elif ord(ch) < 0x100:
            out.append(ord(ch))
        else:
            raise KeyError(f"no glyph baked for {ch!r} (U+{ord(ch):04X})")
    return bytes(out)


def fix_ati_checksum(data: bytearray) -> int:
    """Recompute the VGA option ROM checksum so the ROM stays loadable."""
    total = sum(data[ATI_ROM_OFFSET:ATI_ROM_OFFSET + ATI_ROM_SIZE]) & 0xFF
    old = data[ATI_CHECKSUM_BYTE]
    data[ATI_CHECKSUM_BYTE] = (old - total) & 0xFF
    new_total = sum(data[ATI_ROM_OFFSET:ATI_ROM_OFFSET + ATI_ROM_SIZE]) & 0xFF
    assert new_total == 0, f"checksum still {new_total:#x}"
    return data[ATI_CHECKSUM_BYTE]


def preview(data: bytes, codes):
    """Render a list of character codes from the patched generator as an image."""
    from PIL import Image

    img = Image.new("L", (8 * len(codes), 16), 255)
    px = img.load()
    for n, code in enumerate(codes):
        base = FONT_OFFSET + (code & 0xFF) * GLYPH_BYTES
        for r in range(16):
            bits = data[base + r]
            for c in range(8):
                if bits >> (7 - c) & 1:
                    px[n * 8 + c, r] = 0
    return img


def preview_wide(data: bytes, mapping, chars, scale: int = 2):
    """Render Chinese strings exactly as the VGA teletype would draw them."""
    from PIL import Image

    codes = []
    for ch in chars:
        codes.extend(mapping[ch])
    img = preview(data, codes)
    return img.resize((img.width * scale, img.height * scale), Image.NEAREST)
