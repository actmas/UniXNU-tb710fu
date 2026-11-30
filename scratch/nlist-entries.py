#!/usr/bin/env python3
"""nlist-entries.py OLD NEW : like nlist-diff but ignores Rust-mangled (__R...) and
C++ private symbols; shows the C/ObjC entry surface of both plugins and which of
the OLD non-mangled externals are missing in NEW. Then greps the repo for the
plugin entry names the kernel-side loader resolves.
"""
import struct
import sys
from pathlib import Path


def symbols(path):
    b = Path(path).read_bytes()
    ncmds = struct.unpack_from('<I', b, 16)[0]
    off = 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', b, off)
        if cmd == 0x2:
            _, _, symoff, nsyms, stroff, _ = struct.unpack_from('<IIIIII', b, off)
        off += size
    out = {}
    for i in range(nsyms):
        strx, typ, sect, desc, val = struct.unpack_from('<IBBHQ', b, symoff + 16 * i)
        end = b.index(b'\0', stroff + strx)
        out[b[stroff + strx:end].decode(errors='replace')] = (typ, sect, val)
    return out


def surface(d):
    return {k for k, (t, s, v) in d.items()
            if t & 0x01 and s != 0 and not k.startswith('__R')}


old, new = symbols(sys.argv[1]), symbols(sys.argv[2])
so, sn = surface(old), surface(new)
print(f'C/ObjC/C++ external surface: old={len(so)} new={len(sn)}')
missing = sorted(so - sn)
print(f'--- surface symbols only in OLD ({len(missing)}) ---')
for s in missing[:120]:
    print('  ', s)
print(f'--- surface symbols only in NEW ({len(sn - so)}) ---')
for s in sorted(sn - so)[:60]:
    print('  ', s)
print('--- NEW entry-like symbols ---')
for s in sorted(sn):
    if any(k in s.lower() for k in ('metal', 'plugin', 'register', 'native', 'create', 'agx', 'ioaccel', 'iogpu', 'bundle', 'start', 'init')):
        print('  ', s)
