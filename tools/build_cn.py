"""Build a Chinese-localised CPQP2901.92F image.

The pipeline has three independent, individually verifiable stages:

1. ``bios_l10n.strip`` - repoint every French/Italian/German/Spanish record of
   the four language tables at the English block so the localised message
   blocks become free space and stop being reachable.
2. ``fontpatch.bake`` - recycle the now unused 0x80..0xFF half of the VGA code
   page as **64 two-cell Chinese glyphs** (left 8 columns in code 2k, right 8
   columns in code 2k+1).  The renderer is untouched: consecutive teletype
   output joins the halves into a 16x16 character.
3. message rewriting - the English strings are replaced by bilingual lines
   whose Chinese part uses the baked glyphs.  Because a Chinese character costs
   two bytes, only the highest-value strings are localised and each rewrite is
   length-checked against the space it had before.

Every stage is reversible and the finished image only differs from stock in
message blocks, the character generator and the VGA option ROM checksum.
"""

from __future__ import annotations

import os
import struct
import sys

import bdf
import bios_l10n
import fontpatch

# ---------------------------------------------------------------------------
# What to translate.  The key is the *exact* English string in the ROM, the
# value is the Chinese replacement.  ``{}`` style slugs are not supported on
# purpose: the firmware prints placeholders itself ("XXXXX MB") so the Chinese
# text is kept short and the numbers stay where the code expects them.
# ---------------------------------------------------------------------------
MESSAGES = [
    # (rom offset, original, chinese, rendered)
    (0x3C3A0, "CPU Diagnostic",                       "CPU \u8bca\u65ad"),
    (0x3C3ED, "XXXXX MB Initialized / ",              "XXXXX MB \u5df2\u521d\u59cb\u5316 / "),
    (0x3C405, "XXXXX MB Tested / ",                   "XXXXX MB \u5df2\u6d4b\u8bd5 / "),
    (0x3C418, "XXXXX MB OK / ",                       "XXXXX MB \u826f / "),
    (0x3C427, "XXXXX MB Detected",                    "XXXXX MB \u5df2\u68c0\u6d4b"),
    (0x3C439, "Initializing Memory - Please Wait",    "\u6b63\u5728\u521d\u59cb\u5316\u5185\u5b58 - \u8bf7\u7a0d\u5019"),
    (0x3C45B, "Errors Detected - ESC to Exit",        "\u68c0\u6d4b\u5230\u9519\u8bef - ESC \u9000\u51fa"),
    (0x3C479, "    Not Installed",                    "    \u672a\u5b89\u88c5"),
    (0x3C48B, "    Installed",                        "    \u5df2\u5b89\u88c5"),
    (0x3C499, "Indeterminate Size",                   "\u5bb9\u91cf\u672a\u77e5"),
    (0x3C4AC, "Disabled",                             "\u5df2\u7981\u7528"),
    (0x3C4B5, "                         Testing Memory...",
     "                         \u6b63\u5728\u6d4b\u8bd5\u5185\u5b58..."),
    (0x3C4E0, "                    Initializing Memory...",
     "                    \u6b63\u5728\u521d\u59cb\u5316\u5185\u5b58..."),
    (0x3C50B, " Installed",                           " \u5df2\u5b89\u88c5"),
    (0x3C516, " Proc X :",                            " CPU X :"),
    (0x3C520, "Status   Slot         CPU Information",
     "\u72b6\u6001     \u63d2\u69fd         CPU \u4fe1\u606f"),
    (0x3C546, "         Using X Processor",
     "         \u4f7f\u7528 X \u4e2a\u5904\u7406\u5668"),
]

# Strings that are printed by the menu itself rather than from a message block
BANNER = (0x38000, "Diagnostic Utility, Version 2.02a\r\n"
                   "Copyright 1982, 2002 Hewlett-Packard Development Group, L.P. ")
BANNER_CN = ("\u8bca\u65ad\u5de5\u5177 \u7248\u672c 2.02a\r\n"
             "Copyright 1982, 2002 Hewlett-Packard\u5f00\u53d1\u96c6\u56e2 L.P.")


def encoded_length(text: str) -> int:
    """Bytes a Chinese string occupies in the ROM (ASCII 1 byte, CJK 2 bytes)."""
    return sum(1 if ord(ch) < 0x80 else 2 for ch in text)


def collect_glyphs(messages, banner_cn):
    """Every CJK code point that the replacements need, in first-use order."""
    chars = []
    for text in list(messages) + [banner_cn]:
        for ch in text:
            if ord(ch) > 0x7F and ch not in chars:
                chars.append(ch)
    return chars


def load_image(path: str) -> bytearray:
    """Accept either a raw 1 MiB image or a whole ROMPaq container."""
    raw = open(path, "rb").read()
    if len(raw) == 0x100000:
        return bytearray(raw)
    import cpqrom
    image, _chunks = cpqrom.unpack(raw)
    if len(image) != 0x100000:
        raise SystemExit(f"{path}: not a DL380 G3 BIOS image")
    return bytearray(image)


def build(stock_path: str, bdf_path: str, out_path: str, verbose: bool = True):
    data = load_image(stock_path)

    # ---- stage 1: repoint the four language tables at English ---------------
    bios_l10n.strip(data)
    problems = bios_l10n.verify(data)
    if problems:
        raise SystemExit("language strip failed: " + "; ".join(problems))

    # the glyph range must not be used by any still-reachable string
    busy = bios_l10n.reachable_high_bytes(data)
    if busy:
        raise SystemExit(
            "reachable text still uses glyph codes "
            f"{[hex(b) for b in busy]}; refusing to overwrite them")

    # ---- stage 2: bake the Chinese half-glyphs -----------------------------
    rendered = [(off, orig, cn) for off, orig, cn in MESSAGES]
    chars = collect_glyphs([cn for _o, _s, cn in rendered], BANNER_CN)
    glyphs = bdf.lookup(bdf_path, [ord(c) for c in chars])
    missing = [c for c in chars if ord(c) not in glyphs]
    if missing:
        raise SystemExit(f"font has no glyph for: {missing}")
    if len(chars) > fontpatch.MAX_WIDE_GLYPHS:
        raise SystemExit(
            f"{len(chars)} distinct Chinese characters needed, "
            f"only {fontpatch.MAX_WIDE_GLYPHS} slots available"
        )
    mapping = fontpatch.bake(data, [(c, glyphs[ord(c)]) for c in chars])

    # ---- stage 3: rewrite the English messages -----------------------------
    for off, orig, cn in rendered:
        room = len(orig) + 1                       # include the NUL
        text = fontpatch.encode(cn, mapping)
        if len(text) + 1 > room:
            if verbose:
                print(f"  skip {off:#07x}: {cn!r} needs {len(text) + 1} > {room} bytes")
            continue
        # The NUL must stay at the original position: the paginated index table
        # at 0x9F000 addresses this area in 0x20-byte steps, so a string that
        # ends early would make the next one start at the wrong offset.  Pad
        # with spaces up to the original terminator and keep exactly one NUL.
        data[off:off + room] = text + b" " * (room - len(text) - 1) + b"\x00"
        if verbose:
            print(f"  {off:#07x} {orig!r} -> {cn!r} ({len(text) + 1}/{room} bytes)")

    # ---- banner: the handle-0 string has its own room until 0x380B6 --------
    off, orig = BANNER
    room = len(orig) + 1
    text = fontpatch.encode(BANNER_CN, mapping)
    if len(text) + 1 <= room:
        data[off:off + room] = text + b"\x00" * (room - len(text))
        blob = text + b"\x00"
        if verbose:
            print(f"  {off:#07x} banner -> {BANNER_CN!r} ({len(blob)}/{room} bytes)")
    elif verbose:
        print(f"  skip banner: needs {len(text) + 1} > {room} bytes")

    # ---- finish ------------------------------------------------------------
    fontpatch.fix_ati_checksum(data)
    open(out_path, "wb").write(data)
    if verbose:
        print(f"\nwrote {out_path} ({len(data)} bytes), {len(chars)} Chinese glyphs baked")
    return mapping, data


def main(argv):
    if len(argv) < 4:
        print(__doc__)
        print("usage: build_cn.py <stock.bin> <unifont16.bdf> <out.bin>")
        return 2
    build(argv[1], argv[2], argv[3])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
