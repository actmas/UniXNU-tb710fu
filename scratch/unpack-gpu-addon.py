"""Unpack the NGPUADD2 addon and confirm the memoryless fix shipped.

The container is not searchable as raw bytes: every entry body is zlib-compressed
(UniXNU scripts/make-gpu-addon.py, read back by addon-add-dir.py), so the 21.9 MB
plugin compresses into part of a 13.8 MB blob. The earlier raw-string scan
therefore proved nothing about the patch.

Layout, from addon-add-dir.py:

    b'NGPUADD2' | u32 count | u32 pad | u64 total
    per entry: u32 name_len, u32 mode, u64 raw_len, u64 packed_len,
               name (padded to 8), body (zlib, padded to 8)
"""
import struct
import sys
import zlib
from pathlib import Path

BIN = Path(sys.argv[1] if len(sys.argv) > 1 else
           r'D:\unixnu-tb710fu-clean\out\gpu-addon-46205640765\gpuaddon.bin')
NEEDLE = b'memoryless textures are made private'


def pad8(n):
    return (n + 7) & ~7


def main():
    data = BIN.read_bytes()
    if data[:8] != b'NGPUADD2':
        raise SystemExit('not an NGPUADD2 container')
    count = struct.unpack_from('<I', data, 8)[0]
    total = struct.unpack_from('<Q', data, 16)[0]
    print(f'entries={count} total={total} file={len(data)}')

    at = 24
    hits = []
    for i in range(count):
        name_len, mode, raw_len, packed_len = struct.unpack_from('<IIQQ', data, at)
        at += 24
        name = data[at:at + name_len].decode()
        at += pad8(name_len)
        body = zlib.decompress(data[at:at + packed_len])
        at += pad8(packed_len)

        assert len(body) == raw_len, f'{name}: {len(body)} != {raw_len}'
        n = body.count(NEEDLE)
        print(f'  [{i}] {name}  raw={raw_len}  packed={packed_len}  needle={n}')
        if n:
            hits.append((name, n, body))

    print()
    if not hits:
        print('MEMORYLESS FIX NOT FOUND in any unpacked entry')
        return 2

    for name, n, body in hits:
        print(f'MEMORYLESS FIX PRESENT in {name} ({n} occurrence)')
        # Show the surrounding bytes so the match is identifiable, not a coincidence.
        i = body.find(NEEDLE)
        window = body[max(0, i - 64):i + len(NEEDLE) + 64]
        printable = ''.join(chr(c) if 32 <= c < 127 else '.' for c in window)
        print(f'  context: {printable}')

    # Write the plugin out so it can be inspected or codesigned again if needed.
    for name, n, body in hits:
        out = BIN.parent / Path(name.replace('\x00', '')).name
        out.write_bytes(body)
        print(f'  wrote {out} ({len(body)} bytes)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
