#!/usr/bin/env python3
"""Render the diagrams used by the operation guide.

Everything is drawn with ImageMagick primitives (``convert -draw``) rather than
an SVG library, because the sandbox has no ``rsvg-convert`` and no CJK font.
Labels are therefore English -- the commands, device names and error strings
they annotate are English too, so nothing is lost.  The prose that explains
each diagram is in ``docs/HOWTO-ILO.md``.

Usage::

    python3 tools/diagrams.py                 # all diagrams into docs/img/
    python3 tools/diagrams.py --outdir X      # somewhere else
    python3 tools/diagrams.py --list          # what would be drawn
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile

FONT = "DejaVu-Sans"
FONT_B = "DejaVu-Sans-Bold"
MONO = "DejaVu-Sans-Mono"

INK = "#1f2d3d"        # body text
MUTED = "#5a6b7d"      # secondary text
RULE = "#c8d2dc"       # separators
PAPER = "#ffffff"
BAND = "#eef3f7"       # header band
BLUE = "#2f6ea5"
GREEN = "#2e7d4f"
AMBER = "#b7791f"
RED = "#b03a3a"
GREY = "#8496a8"

IMAGES = {}


def cmd(*args):
    return ["convert", *map(str, args)]


class Canvas:
    """Collect drawing operations, then hand them to `convert` as argv.

    ImageMagick's MVG parser rejects ``pointsize`` inside a file, so the
    operations are accumulated as ``(state, draw-string)`` pairs and replayed
    through ``-fill/-stroke/-font/-pointsize ... -draw`` arguments instead.
    """

    def __init__(self, width, height, background=PAPER):
        self.w, self.h = width, height
        self.bg = background
        self.ops = []            # list of (style dict, list of draw commands)

    def _emit(self, style, *draws):
        self.ops.append((style, list(draws)))

    # -- primitives -------------------------------------------------------
    def rect(self, x, y, w, h, fill=BAND, stroke=None, width=1, radius=0):
        style = {"fill": fill or "none", "stroke": stroke or "none",
                 "strokewidth": width}
        if radius:
            self._emit(style, f"roundrectangle {x},{y} {x+w},{y+h} {radius},{radius}")
        else:
            self._emit(style, f"rectangle {x},{y} {x+w},{y+h}")

    def line(self, x1, y1, x2, y2, color=RULE, width=1, dash=None):
        style = {"fill": "none", "stroke": color, "strokewidth": width}
        if dash:
            style["dash"] = dash
        self._emit(style, f"line {x1},{y1} {x2},{y2}")

    def arrow(self, x1, y1, x2, y2, color=BLUE, width=2, size=7):
        import math
        self.line(x1, y1, x2, y2, color, width)
        a = math.atan2(y2 - y1, x2 - x1)
        p1 = (x2 - size * math.cos(a - 0.45), y2 - size * math.sin(a - 0.45))
        p2 = (x2 - size * math.cos(a + 0.45), y2 - size * math.sin(a + 0.45))
        self._emit({"fill": color, "stroke": color, "strokewidth": 1},
                   f"polygon {x2},{y2} {p1[0]:.1f},{p1[1]:.1f} {p2[0]:.1f},{p2[1]:.1f}")

    def text(self, x, y, s, size=13, color=INK, font=FONT, anchor="start"):
        if anchor == "middle":
            # ImageMagick has no text-anchor; approximate by shifting.
            x = x - len(s) * size * 0.29
        elif anchor == "end":
            x = x - len(s) * size * 0.58
        s = _esc(s)
        self._emit({"fill": color, "stroke": "none", "font": font,
                    "pointsize": size},
                   f"text {x:.0f},{y} '{s}'")

    def save(self, path):
        args = ["convert", "-size", f"{self.w}x{self.h}", f"xc:{self.bg}"]
        for style, draws in self.ops:
            if "font" in style:
                args += ["-font", style["font"], "-pointsize", str(style["pointsize"])]
            args += ["-fill", style.get("fill", "none"),
                     "-stroke", style.get("stroke", "none"),
                     "-strokewidth", str(style.get("strokewidth", 1))]
            if style.get("dash"):
                args += ["-draw", f"stroke-dasharray {style['dash']}"]
            for d in draws:
                args += ["-draw", d]
        args.append(path)
        subprocess.run(args, check=True)
        print(f"  {path}")


def _esc(s: str) -> str:
    r"""Escape a string for ImageMagick's -draw text primitive.

    Inside ``-draw "text x,y '...'"`` a literal single quote ends the string, so
    it is replaced by a typographic apostrophe rather than escaped.  The
    replacement must be the real character: passing a ``\u`` escape through to
    ImageMagick prints it literally.
    """
    return s.replace(chr(39), chr(0x2019))


# ---------------------------------------------------------------------------
# diagrams
# ---------------------------------------------------------------------------

def d_why_failed(path):
    """Why `python -m http.server` cannot feed iLO."""
    c = Canvas(900, 400)
    c.text(30, 34, "Why the virtual-media mount silently failed", 17, INK, FONT_B)
    c.text(30, 56, "iLO 1.70 addendum p.23: the web server must support the Range header",
           12, MUTED)

    # left: plain http.server
    c.rect(30, 80, 400, 130, "#fdf2f2", RED, 2, 8)
    c.text(48, 106, "python3 -m http.server", 14, RED, MONO)
    c.text(48, 130, "GET  /boot.img", 12, INK, MONO)
    c.text(48, 150, "Range: bytes=0-511", 12, INK, MONO)
    c.text(48, 176, "200 OK   +   the WHOLE file", 13, RED, FONT_B)
    c.text(48, 196, "no Accept-Ranges, no Content-Range", 11, MUTED)
    c.text(250, 240, "iLO gives up", 12, RED, FONT_B)

    # right: vmserver.py
    c.rect(470, 80, 400, 130, "#eef7f1", GREEN, 2, 8)
    c.text(488, 106, "tools/vmserver.py", 14, GREEN, MONO)
    c.text(488, 130, "GET  /boot.img", 12, INK, MONO)
    c.text(488, 150, "Range: bytes=0-511", 12, INK, MONO)
    c.text(488, 176, "206 Partial Content", 13, GREEN, FONT_B)
    c.text(488, 196, "Content-Range: bytes 0-511/737280", 11, MUTED)
    c.text(690, 240, "iLO mounts the image", 12, GREEN, FONT_B)

    # bottom rule
    c.line(30, 268, 870, 268, RULE, 1)
    c.text(30, 292, "The same image, the same iLO -- only the HTTP server changed.",
           12, INK, FONT_B)
    c.text(30, 318, "Symptom is always the same: 'connected' in the CLP status, but the",
           11, MUTED)
    c.text(30, 336, "server never sees a byte of it, and nothing useful is logged.", 11, MUTED)

    c.text(30, 372, "Verified:  curl -H 'Range: bytes=512-1023' -> 206, 512 bytes, exact",
           11, GREEN, MONO)
    c.save(path)


def d_boot_chain(path):
    """What the G3 BIOS will and will not boot from."""
    c = Canvas(900, 330)
    c.text(30, 34, "G3 boot devices (decoded from P29 at 0xD7390)", 17, INK, FONT_B)
    c.text(30, 56, "The IPL list has exactly four entries -- and USB is not one of them",
           12, MUTED)

    items = [
        ("Floppy Drive (A:)", "virtual floppy WORKS", GREEN),
        ("Hard Drive (C:)", "normal disk", MUTED),
        ("CD-ROM", "USB-emulated; not bootable", AMBER),
        ("NIC", "PXE / iPXE", MUTED),
    ]
    x = 30
    for name, note, color in items:
        c.rect(x, 90, 200, 86, PAPER, color, 2, 6)
        c.rect(x, 90, 200, 24, color, None, 0)
        c.text(x + 12, 107, name, 12, PAPER, FONT_B)
        c.text(x + 12, 140, note, 11, INK)
        x += 212

    c.text(30, 208, "HP advisory (2005): DL380 G3 does not support legacy-mode USB,",
           12, RED, FONT_B)
    c.text(30, 228, "so USB-based virtual media cannot be booted.  IDE-emulated", 12, INK)
    c.text(30, 246, "virtual floppy is presented as a standard BIOS floppy (drive A)", 12, INK)
    c.text(30, 264, "and therefore lands on the one device the G3 does boot.", 12, INK)

    c.line(30, 284, 870, 284, RULE, 1)
    c.text(30, 306, "=> use the .img path for iLO virtual media on this machine, not .iso",
           12, GREEN, FONT_B)
    c.save(path)


def d_pipeline(path):
    """The whole chain, end to end."""
    c = Canvas(940, 300)
    c.text(30, 32, "End-to-end: from an image on disk to a booted G3", 17, INK, FONT_B)

    steps = [
        ("1  build", ["mkflash.py", "raw 1.44 MB .img"]),
        ("2  serve", ["vmserver.py", "Range-capable HTTP"]),
        ("3  attach", ["ilo_config.py", "/map1/oemhp_vm/floppydr"]),
        ("4  boot", ["BIOS IPL", "Floppy Drive (A:)"]),
    ]
    x = 30
    for i, (title, lines) in enumerate(steps):
        c.rect(x, 64, 200, 96, PAPER, BLUE, 2, 6)
        c.rect(x, 64, 200, 26, BLUE, None, 0)
        c.text(x + 12, 82, title, 12, PAPER, FONT_B)
        for j, ln in enumerate(lines):
            c.text(x + 12, 116 + j * 18, ln, 11, INK, MONO)
        if i < len(steps) - 1:
            c.arrow(x + 202, 112, x + 210, 112, BLUE, 2, 7)
        x += 212

    c.line(30, 186, 910, 186, RULE, 1)
    c.text(30, 210, "Each step has a verifiable checkpoint:", 12, INK, FONT_B)
    checks = [
        "1  sum(open(img,'rb').read()) % 512 == 0, boot sig 55AA at offset 510",
        "2  curl -H 'Range: bytes=0-511' -o /dev/null -w '%{http_code}' -> 206",
        "3  vm floppy get   ->   Image Inserted = Connected",
        "4  console shows:  Attempting Boot From Floppy Drive (A:)",
    ]
    for j, ln in enumerate(checks):
        c.text(40, 234 + j * 17, ln, 10.5, MUTED, MONO)
    c.save(path)


def d_licence(path):
    """What is licensed and what is not."""
    c = Canvas(860, 360)
    c.text(30, 34, "iLO 1 licensing: what the trial key actually unlocks", 17, INK, FONT_B)
    c.text(30, 56, "Virtual media is a licensed feature; the 60-90 day trial key is enough",
           12, MUTED)

    rows = [
        ("Virtual Floppy (drive A)", "yes", "bootable on G3", GREEN),
        ("Virtual CD-ROM", "yes", "USB-emulated -> not bootable on G3", AMBER),
        ("Virtual USB key", "yes", "needs legacy USB -> not on G3", AMBER),
        ("Remote graphical console", "yes", "needs an old Java runtime", AMBER),
        ("SSH + SMASH CLP", "always", "no licence needed, scriptable", GREEN),
        ("IPMI over LAN", "always", "no licence needed", GREEN),
    ]
    y = 84
    c.rect(30, y, 800, 24, BAND, None, 0)
    c.text(42, y + 17, "feature", 11, MUTED, FONT_B)
    c.text(430, y + 17, "licence", 11, MUTED, FONT_B)
    c.text(520, y + 17, "practical note on a DL380 G3", 11, MUTED, FONT_B)
    y += 24
    for name, lic, note, color in rows:
        c.line(30, y + 26, 830, y + 26, RULE, 1)
        c.text(42, y + 18, name, 12, INK)
        c.text(430, y + 18, lic, 12, color, FONT_B)
        c.text(520, y + 18, note, 11, MUTED)
        y += 27

    c.text(30, y + 40, "Enter the key at:  Administration -> Licensing  (web), or", 12, INK)
    c.text(30, y + 60, "set /map1/license  (CLP) -- then reset iLO.", 12, INK, MONO)
    c.save(path)


def d_brick_risk(path):
    """Where to stop, and why."""
    c = Canvas(880, 320)
    c.text(30, 34, "Change risk ladder: stop before the last rung", 17, INK, FONT_B)

    rungs = [
        ("iLO settings over CLP", "no risk, reversible", GREEN, 300),
        ("iLO firmware 1.96 via web upload", "low, boot block self-recovers", GREEN, 380),
        ("BIOS via virtual floppy", "medium, two ROM banks, ROMPAQ recovery", AMBER, 460),
        ("BIOS with iPXE in a free slot", "medium, rollback is byte-exact", AMBER, 540),
        ("replacing iLO altogether", "HIGH -- iLO 1 has no recovery switch", RED, 620),
    ]
    for i, (name, note, color, w) in enumerate(rungs):
        y = 64 + i * 44
        c.rect(30, y, w, 34, PAPER, color, 2, 5)
        c.text(42, y + 22, name, 12, INK)
        c.text(w + 42, y + 22, note, 11, color)
    c.text(30, 300, "The line to hold: everything above is recoverable on the machine itself.",
           12, INK, FONT_B)
    c.save(path)


DIAGRAMS = {
    "why-vm-failed.png": d_why_failed,
    "g3-boot-chain.png": d_boot_chain,
    "vm-pipeline.png": d_pipeline,
    "ilo-licensing.png": d_licence,
    "risk-ladder.png": d_brick_risk,
}


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap.add_argument("--outdir", default=os.path.join(root, "docs", "img"))
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args(argv[1:])

    if args.list:
        for name in DIAGRAMS:
            print(name)
        return 0

    if not shutil.which("convert"):
        print("ImageMagick 'convert' not found", file=sys.stderr)
        return 1

    os.makedirs(args.outdir, exist_ok=True)
    print(f"writing diagrams to {args.outdir}")
    for name, fn in DIAGRAMS.items():
        fn(os.path.join(args.outdir, name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
