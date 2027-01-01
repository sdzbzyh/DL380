"""Emulate tools/BIOSDUMP.COM under Unicorn against a fake FWH window.

This is the verification harness for the DOS ROM reader (see
tools/dosreader.S).  It loads the .COM into a 16-bit Unicorn CPU,
maps a known pattern at 0xFFF00000, intercepts the DOS int 21h
calls the program makes (create/write/close/print/exit), and checks
that the produced BIOSDUMP.BIN is byte-identical to the pattern.

It caught two real bugs that would have crashed on hardware:
the code32 descriptor base must be the load base, and PE must be
cleared before loading real-mode segment values on the way back.

Requires: pip install unicorn   (analysis machine only; the target
server never runs Python -- it runs BIOSDUMP.COM from a DOS floppy)

    python3 tools/emulate_dosreader.py [path-to-BIOSDUMP.COM]
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

from unicorn import Uc, UcError, UC_ARCH_X86, UC_HOOK_CODE, UC_HOOK_INTR, UC_MODE_16
from unicorn.x86_const import (
    UC_X86_REG_AH, UC_X86_REG_AL, UC_X86_REG_AX, UC_X86_REG_CS,
    UC_X86_REG_CX, UC_X86_REG_DS, UC_X86_REG_DX, UC_X86_REG_EIP,
    UC_X86_REG_EFLAGS, UC_X86_REG_ES, UC_X86_REG_SP, UC_X86_REG_SS,
)

LOAD = 0x10000            # PSP segment 0x1000; .COM code starts at +0x100
ROM_BASE = 0xFFF00000
ROM_SIZE = 0x100000


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    com_path = argv[0] if argv else str(Path(__file__).with_name("BIOSDUMP.COM"))
    com = Path(com_path).read_bytes()

    uc = Uc(UC_ARCH_X86, UC_MODE_16)
    uc.mem_map(0x0, 0x200000)                 # 2 MiB conventional RAM
    uc.mem_map(ROM_BASE, ROM_SIZE)            # fake FWH window
    pattern = b"".join(struct.pack("<I", i) for i in range(0, ROM_SIZE, 4))
    uc.mem_write(ROM_BASE, pattern)
    uc.mem_write(LOAD + 0x100, com)           # .COM: code at PSP+0x100

    for reg, val in [(UC_X86_REG_CS, 0x1000), (UC_X86_REG_DS, 0x1000),
                     (UC_X86_REG_ES, 0x1000), (UC_X86_REG_SS, 0x1000),
                     (UC_X86_REG_EIP, 0x100), (UC_X86_REG_SP, 0xFFFE),
                     (UC_X86_REG_EFLAGS, 0x202)]:
        uc.reg_write(reg, val)

    out = bytearray()
    state = {"exit": None, "closed": False, "created": None}
    count = [0]

    def ds_phys(off):
        return (uc.reg_read(UC_X86_REG_DS) << 4) + off

    def hook_intr(uc_, intno, _):
        if intno != 0x21:
            uc_.emu_stop()
            return
        ah = uc_.reg_read(UC_X86_REG_AH)
        if ah == 0x3C:      # create file
            dx = uc_.reg_read(UC_X86_REG_DX) & 0xFFFF
            state["created"] = uc_.mem_read(ds_phys(dx), 16).split(b"\0")[0]
            uc_.reg_write(UC_X86_REG_AX, 0x40)
        elif ah == 0x40:    # write handle
            cx = uc_.reg_read(UC_X86_REG_CX) & 0xFFFF
            dx = uc_.reg_read(UC_X86_REG_DX) & 0xFFFF
            out.extend(uc_.mem_read(ds_phys(dx), cx))
            uc_.reg_write(UC_X86_REG_AX, cx)
        elif ah == 0x3E:    # close
            state["closed"] = True
        elif ah == 0x4C:    # exit
            state["exit"] = uc_.reg_read(UC_X86_REG_AL) & 0xFF
            uc_.emu_stop()
            return
        # 0x02 / 0x09 (console out) need no handling; clear CF (success)
        uc_.reg_write(UC_X86_REG_EFLAGS, uc_.reg_read(UC_X86_REG_EFLAGS) & ~1)

    def hook_code(uc_, _addr, _size, _ud):
        count[0] += 1
        if count[0] > 20_000_000:
            uc_.emu_stop()

    uc.hook_add(UC_HOOK_INTR, hook_intr)
    uc.hook_add(UC_HOOK_CODE, hook_code)
    try:
        uc.emu_start(LOAD + 0x100, 0, timeout=120 * 1_000_000)
    except UcError as exc:
        print(f"FAIL: emulation error: {exc}")
        return 1

    ok = (state["exit"] == 0 and state["closed"]
          and state["created"] == b"BIOSDUMP.BIN"
          and bytes(out) == pattern)
    print(f"created={state['created']!r} closed={state['closed']} "
          f"exit={state['exit']} bytes={len(out)} match={bytes(out) == pattern}")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
