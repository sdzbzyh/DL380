"""FAT12 read/write for the ROM-resident "Virtual Install Disk".

The DL380 G3 BIOS contains a 1.44 MB FAT12 image starting at offset 0x10000 of
the flash.  It is ``tot16 == 2880`` sectors, but only ~0x21A00 bytes are
actually used, so the region between the end of the data area and the next
structure (~0x37FFF) is free scratch space.

This module implements the minimum needed to inspect and edit the volume:
  * list directory entries and read files,
  * extract/insert files without changing the on-disk layout of anything else
    (i.e. it never moves existing clusters), and
  * pack/unpack **raw 8.3 entries only** (LFN entries are dropped), which is
    what the BIOS' own FAT reader can cope with.
"""

from __future__ import annotations

import struct

ATTR_DIRECTORY = 0x10
ATTR_ARCHIVE = 0x20
ATTR_LFN = 0x0F


class FatError(Exception):
    pass


class Volume:
    def __init__(self, data: bytes):
        self.data = bytearray(data)
        bs = self.data[:0x200]
        if bs[510:512] != b"\x55\xaa":
            raise FatError("no 0x55AA boot signature")
        (self.bps, self.spc, self.reserved, self.nfats,
         root_entries, self.tot16, media, self.fatsz) = struct.unpack(
            "<HBHBHHBH", bs[11:24])
        if self.bps != 512 or self.spc not in (1, 2, 4, 8):
            raise FatError("unsupported BPB")
        self.root_off = self.reserved * self.bps + self.nfats * self.fatsz * self.bps
        self.root_entries = root_entries
        self.data_off = self.root_off + ((root_entries * 32 + 511) // 512) * self.bps
        total = self.tot16 or struct.unpack_from("<I", bs, 32)[0]
        self.cluster_count = (total - (self.data_off - 0) // self.bps) // self.spc
        self.cluster_bytes = 512 * self.spc
        self.fat_off = self.reserved * self.bps

    # -- FAT -----------------------------------------------------------------
    def _fat_get(self, cluster: int) -> int:
        off = self.fat_off + cluster * 3 // 2
        v = self.data[off] | (self.data[off + 1] << 8)
        return (v >> 4) if cluster & 1 else (v & 0xFFF)

    def _fat_set(self, cluster: int, value: int) -> None:
        for i in range(self.nfats):
            off = self.fat_off + i * self.fatsz * 512 + cluster * 3 // 2
            v = self.data[off] | (self.data[off + 1] << 8)
            if cluster & 1:
                v = (v & 0x000F) | ((value & 0xFFF) << 4)
            else:
                v = (v & 0xF000) | (value & 0xFFF)
            self.data[off] = v & 0xFF
            self.data[off + 1] = (v >> 8) & 0xFF

    def _cluster_off(self, cluster: int) -> int:
        return self.data_off + (cluster - 2) * self.cluster_bytes

    # -- directory -----------------------------------------------------------
    def entries(self):
        """Yield (index, raw_entry, name, ext, attr, first_cluster, size)."""
        for i in range(self.root_entries):
            off = self.root_off + i * 32
            e = bytes(self.data[off:off + 32])
            if e[0] == 0x00:
                return
            if e[0] == 0xE5 or e[11] == ATTR_LFN:
                yield i, e, None, None, e[11], None, None
                continue
            name = e[0:8].decode("latin-1").rstrip()
            ext = e[8:11].decode("latin-1").rstrip()
            first = struct.unpack_from("<H", e, 26)[0]
            size = struct.unpack_from("<I", e, 28)[0]
            yield i, e, name, ext, e[11], first, size

    def listdir(self):
        out = []
        for i, e, name, ext, attr, first, size in self.entries():
            if name is None:
                continue
            out.append({"index": i, "name": name, "ext": ext, "attr": attr,
                        "cluster": first, "size": size,
                        "path": (name + ("." + ext if ext else ""))})
        return out

    def read_file(self, name: str, ext: str = "") -> bytes:
        for i, e, n, x, attr, first, size in self.entries():
            if n == name.upper() and (x or "") == ext.upper():
                chain = []
                c = first
                while 2 <= c < 0xFF8:
                    chain.append(c)
                    c = self._fat_get(c)
                buf = b"".join(bytes(self.data[self._cluster_off(c2):
                                              self._cluster_off(c2) + self.cluster_bytes])
                               for c2 in chain)
                return buf[:size]
        raise FatError("file not found: %s.%s" % (name, ext))

    def delete(self, path: str) -> bool:
        """Remove a file: free its cluster chain and mark the entry deleted."""
        name, _, ext = path.upper().partition(".")
        for i, e, n, x, attr, first, size in self.entries():
            if n == name and (x or "") == ext:
                c = first
                while 2 <= c < 0xFF8:
                    nxt = self._fat_get(c)
                    self._fat_set(c, 0)
                    c = nxt
                off = self.root_off + i * 32
                self.data[off] = 0xE5
                return True
        return False

    def free_clusters(self):
        used = set()
        for c in range(2, self.cluster_count + 2):
            if self._fat_get(c) != 0:
                used.add(c)
        return [c for c in range(2, self.cluster_count + 2) if c not in used]

    def free_root_slot(self) -> int:
        """Index of the first unused root-directory slot.

        ``entries()`` stops at the end-of-directory marker (0x00), so it cannot
        report the free slots that follow the last real entry -- which is
        exactly where a new file has to go.  Walk the raw root directory here
        instead: a 0x00 entry *is* the first free slot, because everything from
        there on is unused.
        """
        for i in range(self.root_entries):
            if self.data[self.root_off + i * 32] in (0x00, 0xE5):
                return i
        raise FatError("root directory is full")

    def write_file(self, path: str, payload: bytes, start_cluster: int | None = None) -> int:
        """Write/replace a file.  Returns the first cluster used.

        Existing clusters may be reused (the file is rewritten in place when it
        has a chain already) so that the layout other records depend on stays
        stable.
        """
        name, _, ext = path.upper().partition(".")
        entry = None
        for i, e, n, x, attr, first, size in self.entries():
            if n == name and (x or "") == ext:
                entry = (i, first, size)
                break
        need = max(1, (len(payload) + self.cluster_bytes - 1) // self.cluster_bytes)
        if entry and entry[1] >= 2:
            chain = []
            c = entry[1]
            while 2 <= c < 0xFF8:
                chain.append(c)
                c = self._fat_get(c)
            if len(chain) < need:
                room = self.free_clusters()
                chain += room[:need - len(chain)]
        else:
            chain = self.free_clusters()[:need]
        if len(chain) < need:
            raise FatError("not enough clusters (%d needed)" % need)
        chain.sort()
        for i, c in enumerate(chain):
            nxt = chain[i + 1] if i + 1 < len(chain) else 0xFFF
            self._fat_set(c, nxt)
            off = self._cluster_off(c)
            chunk = payload[i * self.cluster_bytes:(i + 1) * self.cluster_bytes]
            self.data[off:off + len(chunk)] = chunk
            for b in range(off + len(chunk), off + self.cluster_bytes):
                self.data[b] = 0
        if entry:
            idx = entry[0]
        else:
            idx = self.free_root_slot()
        off = self.root_off + idx * 32
        raw = bytearray(32)
        raw[0:8] = name.encode("latin-1").ljust(8)[:8]
        raw[8:11] = ext.encode("latin-1").ljust(3)[:3]
        raw[11] = ATTR_ARCHIVE
        struct.pack_into("<H", raw, 26, chain[0])
        struct.pack_into("<I", raw, 28, len(payload))
        self.data[off:off + 32] = raw
        return chain[0]

    def bytes_used(self) -> int:
        last = 0
        for i, e, n, x, attr, first, size in self.entries():
            if first and first >= 2:
                c = first
                while 2 <= c < 0xFF8:
                    last = max(last, self._cluster_off(c) + self.cluster_bytes)
                    c = self._fat_get(c)
        return last

    def to_bytes(self) -> bytes:
        return bytes(self.data)


if __name__ == "__main__":
    import sys

    blob = open(sys.argv[1], "rb").read()
    vol = Volume(blob)
    print("cluster size %d, data at 0x%x, clusters %d"
          % (vol.cluster_bytes, vol.data_off, vol.cluster_count))
    for e in vol.listdir():
        print("  %-12s attr=%02x cluster=%3d size=%6d"
              % (e["path"], e["attr"], e["cluster"], e["size"]))
    print("used up to 0x%x, free clusters: %d"
          % (vol.bytes_used(), len(vol.free_clusters())))
