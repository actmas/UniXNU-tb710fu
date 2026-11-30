#!/usr/bin/env python3
"""nlist-diff.py OLD NEW : list Mach-O symbol tables (arm64 nlist_64) and show which
external symbols the new build lost relative to the old one.

2026-11-30: NativeAdrenoMetal.pl86 has 5022 symbols, the memoryless build has 799.
The kernel-side addon loader resolves the plugin entry points by name, so a symbol
that disappears is a load failure regardless of the memoryless change.
"""
import struct
import sys
from pathlib import Path


def symbols(path):
    b = Path(path).read_bytes()
    ncmds = struct.unpack_from('<I', b, 16)[0]
    off = 32
    symoff = stroff = nsyms = 0
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', b, off)
        if cmd == 0x2:  # LC_SYMTAB
            _, _, symoff, nsyms, stroff, _ = struct.unpack_from('<IIIIII', b, off)
        off += size
    out = {}
    for i in range(nsyms):
        strx, typ, sect, desc, val = struct.unpack_from('<IBBHQ', b, symoff + 16 * i)
        end = b.index(b'\0', stroff + strx)
        name = b[stroff + strx:end].decode(errors='replace')
        out[name] = (typ, sect, val)
    return out


old, new = symbols(sys.argv[1]), symbols(sys.argv[2])
ext = lambda d: {k for k, (t, s, v) in d.items() if t & 0x01 and s != 0}  # N_EXT and defined in a section
lost = sorted(ext(old) - ext(new))
gained = sorted(ext(new) - ext(old))
print(f'old: {len(old)} symbols ({len(ext(old))} external/defined)   new: {len(new)} ({len(ext(new))} external/defined)')
print(f'external symbols only in OLD: {len(lost)}   only in NEW: {len(gained)}')
interesting = [s for s in lost if any(k in s.lower() for k in ('metal', 'agx', 'register', 'plugin', 'device', 'native', 'entry', 'init', 'gpu', 'turnip', 'freedreno', 'vulkan', 'ws', 'composite', 'target'))]
print('--- lost, filtered by GPU/plugin keywords ---')
for s in interesting[:80]:
    print('  ', s)
print('--- lost, first 40 unfiltered ---')
for s in lost[:40]:
    print('  ', s)
print('--- gained (first 30) ---')
for s in gained[:30]:
    print('  ', s)
