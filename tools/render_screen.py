"""Render the patched image's on-screen strings the way the VGA BIOS would.

This is the honest verification we can do without hardware: it reads the
*actual* bytes out of the built image, walks the character generator at
0x8C6F2 exactly like INT 10h AH=0Eh does (one 8x16 cell per byte), and paints
the result.  If a Chinese sentence comes out legible here, the glyph halves are
correct and the string bytes are correct - the only thing left unproven is the
real firmware's cursor handling.

Usage::

    python3 tools/render_screen.py build/cn.bin out.png
"""

from __future__ import annotations

import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0])

import fontpatch                                            # noqa: E402

COLS = 80
ROWS = 25


def _glyph(data, code):
    base = fontpatch.FONT_OFFSET + (code & 0xFF) * fontpatch.GLYPH_BYTES
    return data[base:base + fontpatch.GLYPH_BYTES]


def render_blocks(data: bytes, blocks, scale: int = 2, width_cols: int = COLS):
    """Paint a list of (offset, length) byte ranges as one VGA text frame."""
    from PIL import Image

    # flatten the blocks into a byte stream, honouring \r\n and NUL = end of line
    stream = bytearray()
    for off, length in blocks:
        stream += data[off:off + length]
    lines = [[]]
    col = 0
    for b in stream:
        if b == 0x00 or b == 0x0D:
            continue
        if b == 0x0A:
            lines.append([])
            col = 0
            continue
        lines[-1].append(b)
        col += 1
        if col >= width_cols:
            lines.append([])
            col = 0
    if not lines[-1]:
        lines.pop()
    rows = max(1, len(lines))

    img = Image.new("L", (width_cols * 8 * scale, rows * 16 * scale), 255)
    px = img.load()
    for ry, codes in enumerate(lines):
        for cx, code in enumerate(codes):
            g = _glyph(data, code)
            for r in range(16):
                bits = g[r]
                if not bits:
                    continue
                for c in range(8):
                    if bits >> (7 - c) & 1:
                        for dy in range(scale):
                            for dx in range(scale):
                                px[(cx * 8 + c) * scale + dx,
                                   (ry * 16 + r) * scale + dy] = 0
    return img


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    data = open(argv[1], "rb").read()
    # Only the slots the firmware actually prints.  Stop at 0x3C561: the bytes
    # after it are CPU module records and the now-unreachable French strings.
    import bios_l10n
    end = bios_l10n.ENGLISH_END
    blocks = [
        (0x38000, 0xB6),                 # handle 0: banner + help line
    ]
    for off, s in bios_l10n.strings(data, bios_l10n.ENGLISH_START, end):
        blocks.append((off, len(s) + 1))
    img = render_blocks(data, blocks)
    img.save(argv[2])
    print("wrote", argv[2], img.size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
