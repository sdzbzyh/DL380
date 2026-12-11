"""Pure-Python decompressor for the PKWARE Data Compression Library (DCL).

This is a direct port of Mark Adler's public-domain "blast" (zlib
contrib/blast/blast.c, v1.3), which decodes the "implode" format produced by
PKWARE's Data Compression Library.  The format is NOT the same as PKZIP
"implode"; it is the one used by many late-1990s/early-2000s firmware
containers, including Compaq/HP ROMPaq payloads (see cpqrom.py).

Only decompression is implemented.  The decoder is a generator-friendly,
pure-Python implementation suitable for 64 KB payloads; do not expect
speed records.
"""

MAXBITS = 13
MAXWIN = 4096

# Bit lengths of the literal alphabet, packed 2 symbols per byte
# (high nibble first), exactly as in blast.c.
LITLEN = bytes([
    11, 124, 8, 7, 28, 7, 188, 13, 76, 4, 10, 8, 12, 10, 12, 10, 8, 23, 8,
    9, 7, 6, 7, 8, 7, 6, 55, 8, 23, 24, 12, 11, 7, 9, 11, 12, 6, 7, 22, 5,
    7, 24, 6, 11, 9, 6, 7, 22, 7, 11, 38, 7, 9, 8, 25, 11, 8, 11, 9, 12,
    8, 12, 5, 38, 5, 38, 5, 11, 7, 5, 6, 21, 6, 10, 53, 8, 7, 24, 10, 27,
    44, 253, 253, 253, 252, 252, 252, 13, 12, 45, 12, 45, 12, 61, 12, 45,
    44, 173])
LENLEN = bytes([2, 35, 36, 53, 38, 23])
DISTLEN = bytes([2, 20, 53, 230, 247, 151, 248])

BASE = (3, 2, 4, 5, 6, 7, 8, 9, 10, 12, 16, 24, 40, 72, 136, 264)
EXTRA = (0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8)


class DclError(Exception):
    pass


class _Huffman:
    def __init__(self, rep, n):
        self.count = [0] * (MAXBITS + 1)
        self.symbol = []
        length = []
        i = 0
        for _ in range(n):
            byte = rep[i]
            i += 1
            cnt = (byte >> 4) + 1
            ln = byte & 15
            length.extend([ln] * cnt)
        for ln in length:
            if ln > MAXBITS:
                raise DclError("code length out of range")
            self.count[ln] += 1
        total = len(length)
        if self.count[0] == total:
            raise DclError("empty code")
        left = 1
        for ln in range(1, MAXBITS + 1):
            left <<= 1
            left -= self.count[ln]
            if left < 0:
                raise DclError("over-subscribed code")
        offs = [0] * (MAXBITS + 2)
        offs[1] = 0
        for ln in range(1, MAXBITS):
            offs[ln + 1] = offs[ln] + self.count[ln]
        self.symbol = [0] * total
        for sym, ln in enumerate(length):
            if ln:
                self.symbol[offs[ln]] = sym
                offs[ln] += 1


_LITCODE = _Huffman(LITLEN, len(LITLEN))
_LENCODE = _Huffman(LENLEN, len(LENLEN))
_DISTCODE = _Huffman(DISTLEN, len(DISTLEN))


class _Bits:
    __slots__ = ("data", "pos", "bitbuf", "bitcnt")

    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.bitbuf = 0
        self.bitcnt = 0

    def bits(self, need):
        val = self.bitbuf
        while self.bitcnt < need:
            if self.pos >= len(self.data):
                raise DclError("out of input")
            val |= self.data[self.pos] << self.bitcnt
            self.pos += 1
            self.bitcnt += 8
        self.bitbuf = val >> need
        self.bitcnt -= need
        return val & ((1 << need) - 1)


def _decode(s, h):
    bitbuf = s.bitbuf
    left = s.bitcnt
    code = first = index = 0
    ln = 1
    nxt = 1
    count = h.count
    symbol = h.symbol
    while True:
        while left:
            left -= 1
            code |= (bitbuf & 1) ^ 1
            bitbuf >>= 1
            cnt = count[ln]
            nxt += 1
            if code < first + cnt:
                s.bitbuf = bitbuf
                s.bitcnt = (s.bitcnt - ln) & 7
                return symbol[index + (code - first)]
            index += cnt
            first += cnt
            first <<= 1
            code <<= 1
            ln += 1
        left = (MAXBITS + 1) - ln
        if left == 0:
            break
        if s.pos >= len(s.data):
            raise DclError("out of input")
        bitbuf = s.data[s.pos]
        s.pos += 1
        if left > 8:
            left = 8
    raise DclError("ran out of codes")


def explode(data, expected_size=None):
    """Decompress a PKWARE DCL stream. Returns decompressed bytes.

    If ``expected_size`` is given the output is truncated/padded check is
    performed afterwards (the format itself is self-terminating).
    """
    s = _Bits(data)
    out = bytearray()
    first = True
    lit = s.bits(8)
    if lit > 1:
        raise DclError("bad literal-coded flag")
    dic = s.bits(8)
    if dic < 4 or dic > 6:
        raise DclError("bad dictionary size")

    while True:
        if s.bits(1):
            sym = _decode(s, _LENCODE)
            ln = BASE[sym] + s.bits(EXTRA[sym])
            if ln == 519:
                break
            sym = 2 if ln == 2 else dic
            dist = _decode(s, _DISTCODE) << sym
            dist += s.bits(sym)
            dist += 1
            if first and dist > len(out):
                raise DclError("distance too far back")
            start = len(out) - dist
            for i in range(ln):
                out.append(out[start + i])
            first = False
        else:
            sym = _decode(s, _LITCODE) if lit else s.bits(8)
            out.append(sym)
            first = False
        if expected_size is not None and len(out) > expected_size:
            raise DclError("output larger than expected")
    if expected_size is not None and len(out) != expected_size:
        raise DclError("output size %d != expected %d" % (len(out), expected_size))
    return bytes(out)


def consume(data):
    """Return (output, bytes_consumed)."""
    s = _Bits(data)
    out = bytearray()
    # run explode() logic but report the input position
    first = True
    lit = s.bits(8)
    dic = s.bits(8)
    if lit > 1 or dic < 4 or dic > 6:
        raise DclError("bad stream header")
    while True:
        if s.bits(1):
            sym = _decode(s, _LENCODE)
            ln = BASE[sym] + s.bits(EXTRA[sym])
            if ln == 519:
                break
            sym = 2 if ln == 2 else dic
            dist = _decode(s, _DISTCODE) << sym
            dist += s.bits(sym)
            dist += 1
            if first and dist > len(out):
                raise DclError("distance too far back")
            start = len(out) - dist
            for i in range(ln):
                out.append(out[start + i])
        else:
            sym = _decode(s, _LITCODE) if lit else s.bits(8)
            out.append(sym)
        first = False
    return bytes(out), s.pos


# ---------------------------------------------------------------------------
# Minimal encoder: "stored" (literal-only) DCL streams.
#
# The format has a literal-only mode (header byte lit=0), so a conforming
# stream can be produced without implementing the LZ match finder: every byte
# is emitted as a literal.  Such a stream is ~12% larger than the input, which
# is irrelevant when repacking a firmware container (a 64 KB chunk becomes
# ~72 KB).  This is what cpqrom.pack() uses when a chunk was modified.
# ---------------------------------------------------------------------------

def _canonical_codes(h):
    """Return {symbol: (code, length)} canonical Huffman codes for a table."""
    codes = {}
    code = 0
    for ln in range(1, MAXBITS + 1):
        for sym in h.symbol:
            pass
        break
    # canonical assignment: symbols sorted by (length, symbol)
    pairs = sorted(((ln, sym) for ln, group in
                    ((ln, [s for s in h.symbol if _len_of(h, s) == ln])
                     for ln in range(1, MAXBITS + 1))
                    for sym in group))
    code = 0
    prev = pairs[0][0]
    for ln, sym in pairs:
        code <<= (ln - prev)
        prev = ln
        codes[sym] = (code, ln)
        code += 1
    return codes


def _len_of(h, sym):
    # h.symbol is sorted by length; recover lengths by scanning counts
    idx = h.symbol.index(sym)
    acc = 0
    for ln in range(1, MAXBITS + 1):
        acc += h.count[ln]
        if idx < acc:
            return ln
    raise DclError("symbol not found")


class _BitWriter:
    __slots__ = ("out", "acc", "n")

    def __init__(self):
        self.out = bytearray()
        self.acc = 0
        self.n = 0

    def bit(self, v):
        self.acc |= (v & 1) << self.n
        self.n += 1
        if self.n == 8:
            self.out.append(self.acc)
            self.acc = 0
            self.n = 0

    def bits_lsb(self, value, count):
        for i in range(count):
            self.bit((value >> i) & 1)

    def bits_msb(self, value, count):
        for i in range(count - 1, -1, -1):
            self.bit((value >> i) & 1)

    def flush(self):
        if self.n:
            self.out.append(self.acc)
            self.acc = 0
            self.n = 0
        return bytes(self.out)


_LENCODES = None


def _lencode_table():
    global _LENCODES
    if _LENCODES is None:
        _LENCODES = _canonical_codes(_LENCODE)
    return _LENCODES


def compress_stored(data):
    """Produce a valid PKWARE DCL stream that only uses literals.

    Round-trips through :func:`explode` and through Mark Adler's blast.c.
    """
    w = _BitWriter()
    w.bits_lsb(0, 8)          # lit = 0  -> literals are not Huffman coded
    w.bits_lsb(4, 8)          # dict = 4 -> unused (no distances emitted)
    for b in data:
        w.bit(0)              # literal selector
        w.bits_lsb(b, 8)
    # end-of-stream: length symbol 15 (base 264) + 8 extra bits 255 => 519
    w.bit(1)
    code, ln = _lencode_table()[15]
    w.bits_msb(code ^ ((1 << ln) - 1), ln)   # decoder inverts each bit
    w.bits_lsb(255, 8)
    return w.flush()
