#!/usr/bin/env bash
# Build the Chinese-localised DL380 G3 BIOS (P29) from the stock ROMPaq image.
#
#   ./build.sh              build into build/
#   ./build.sh --check      only run the self-tests
#
# Output:
#   build/CPQP2901.92F.cn     ROMPaq container ready for the flash tool
#   build/cn.bin              raw 1 MiB image (for inspection / QEMU)
#   build/screen.png          rendered preview of the localised POST messages
set -euo pipefail

cd "$(dirname "$0")"
STOCK="cp005041/CPQP2901.92F"
FONT="tools/.cache/UnifontExMono-16.bdf"
OUT="build"

python3 tools/selftest.py

if [ "${1:-}" = "--check" ]; then
  exit 0
fi

mkdir -p "$OUT"

if [ ! -f "$FONT" ]; then
  echo "==> fetching the 16x16 bitmap font (one-off, ~9.7 MB)"
  python3 tools/get_unifont.py
fi

echo "==> unpacking $STOCK"
python3 tools/cpqrom.py "$STOCK" "$OUT/stock.bin" >/dev/null

echo "==> stripping non-English languages + baking Chinese glyphs"
PYTHONPATH=tools python3 tools/build_cn.py "$OUT/stock.bin" "$FONT" "$OUT/cn.bin"

echo "==> re-packing the ROMPaq container"
PYTHONPATH=tools python3 - "$OUT" <<'PY'
import sys, cpqrom
out = sys.argv[1]
blob = open("cp005041/CPQP2901.92F", "rb").read()
img, chunks = cpqrom.unpack(blob)
cn = open(f"{out}/cn.bin", "rb").read()
for i, ch in enumerate(chunks):
    ch.data = cn[i * 0x10000:(i + 1) * 0x10000]
packed = cpqrom.pack(chunks)
open(f"{out}/CPQP2901.92F.cn", "wb").write(packed)
back, _ = cpqrom.unpack(packed)
assert back == cn, "re-packed container does not round-trip"
print(f"    {out}/CPQP2901.92F.cn ({len(packed)} bytes, round-trip verified)")
PY

echo "==> rendering the localised screen"
# The preview needs Pillow; the flashable artefacts above are already complete,
# so a missing dependency here must not fail the build.
if python3 -c "import PIL" 2>/dev/null; then
  python3 tools/render_screen.py "$OUT/cn.bin" "$OUT/screen.png"
else
  echo "    skipped: Pillow is not installed (pip install Pillow to preview)"
fi

echo
echo "done:"
ls -l "$OUT"
