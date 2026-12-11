"""VGA 8x16 character generator used by the DL380 G3 system ROM.

The ROM embeds the onboard ATI Rage XL video BIOS at offset 0x8A000 (32 KB
option ROM).  Like every VGA option ROM of that era it carries an 8x16
character generator: 256 glyphs x 16 bytes, one byte per scan line, MSB is the
leftmost pixel.  In CPQP2901.92F the table starts at **0x8C6F2** (verified by
rendering glyph 0x41 == 'A', 0x21 == '!', 0xB0 == 25% shade, 0x10/0x18 ==
arrows).

VGA text mode has one 256-glyph page per font, so a 16x16 CJK glyph cannot be
stored in a single cell.  :func:`encode_wide` splits a 16x16 bitmap into a left
and a right 8x16 half; writing the two bytes back to back in a string makes the
two adjacent text cells join into the original 16x16 shape.  That is the
mechanism :mod:`romfonts` uses to put Chinese on screen without changing the
renderer.
"""

from __future__ import annotations

import os

FONT_OFFSET = 0x8C6F2
FONT_GLYPHS = 256
GLYPH_BYTES = 16


class Font:
    def __init__(self, data: bytes, offset: int = FONT_OFFSET):
        end = offset + FONT_GLYPHS * GLYPH_BYTES
        if len(data) < end:
            raise ValueError("image too small to hold the character generator")
        self.data = bytearray(data[offset:end])
        self.offset = offset

    def glyph(self, ch: int) -> bytes:
        return bytes(self.data[ch * GLYPH_BYTES:(ch + 1) * GLYPH_BYTES])

    def set_glyph(self, ch: int, rows: bytes) -> None:
        if len(rows) != GLYPH_BYTES:
            raise ValueError("glyph must be exactly 16 scan lines")
        self.data[ch * GLYPH_BYTES:(ch + 1) * GLYPH_BYTES] = rows

    def to_image(self, columns: int = 16, scale: int = 1, only=None):
        """Return a PIL image of the whole font (or a subset of codes)."""
        from PIL import Image

        codes = list(only) if only is not None else list(range(FONT_GLYPHS))
        rows = (len(codes) + columns - 1) // columns
        img = Image.new("L", (columns * 8 * scale, rows * 16 * scale), 255)
        px = img.load()
        for n, ch in enumerate(codes):
            gx = (n % columns) * 8 * scale
            gy = (n // columns) * 16 * scale
            for r in range(16):
                bits = self.data[ch * GLYPH_BYTES + r]
                for c in range(8):
                    if bits >> (7 - c) & 1:
                        for dy in range(scale):
                            for dx in range(scale):
                                px[gx + c * scale + dx, gy + r * scale + dy] = 0
        return img


def encode_wide(bitmap) -> tuple[bytes, bytes]:
    """Split a 16x16 PIL 1-bit image into (left 8x16, right 8x16) glyph rows."""
    left = bytearray(16)
    right = bytearray(16)
    for y in range(16):
        lb = rb = 0
        for x in range(16):
            lit = bitmap.getpixel((x, y))
            if x < 8:
                lb |= (1 if lit else 0) << (7 - x)
            else:
                rb |= (1 if lit else 0) << (15 - x)
        left[y] = lb
        right[y] = rb
    return bytes(left), bytes(right)


def render_text(font: Font, text: str, scale: int = 2):
    """Render a byte string using the font, treating each byte as one 8x16 cell."""
    from PIL import Image

    codes = [c if isinstance(c, int) else ord(c) for c in text]
    img = Image.new("L", (8 * len(codes) * scale, 16 * scale), 255)
    px = img.load()
    for n, code in enumerate(codes):
        g = font.glyph(code & 0xFF)
        for r in range(16):
            for c in range(8):
                if g[r] >> (7 - c) & 1:
                    for dy in range(scale):
                        for dx in range(scale):
                            px[(n * 8 + c) * scale + dx, r * scale + dy] = 0
    return img


def save_preview(font: Font, path: str, scale: int = 2) -> None:
    font.to_image(columns=32, scale=scale).save(path)


if __name__ == "__main__":
    import sys

    img_path = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else "font_preview.png"
    blob = open(img_path, "rb").read()
    f = Font(blob)
    save_preview(f, out)
    print("wrote", out)
    if len(sys.argv) > 3:
        text = sys.argv[3].encode("latin-1")
        render_text(f, text).save(out.replace(".png", "_text.png"))
        print("wrote text sample")
