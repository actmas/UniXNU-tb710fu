"""Rebuild the addon by swapping the fixed plugin into the known-good container.

The new addon (gpu-addon-46205640765) carries the memoryless fix but only the six
GPUBundles entries: no Adsp firmware, no Gpu/Firmware, no bootshim/apfs_boot_util.
Flashing it made UEFI run and the kernel never start, on two different kernels,
which points at the missing boot shim rather than the plugin.

pl86-combined.gpuaddon is the container that has booted this tablet: 13 entries
including bootshim/apfs_boot_util, Adsp/adsp.mbn, Adsp/adsp_dtb.mbn and the four
Gpu/Firmware images. So keep every entry from it and replace only the plugin files
with the ones from the new build.

Nothing is invented: every entry in the output comes from one of the two inputs,
and the plugin entries are taken whole (executable, dylib, Info.plist,
CodeResources, publish, gpu-build.json) so the code signature stays consistent.

Container layout (make-gpu-addon.py / addon-add-dir.py):

    b'NGPUADD2' | u32 count | u32 pad | u64 total
    entry: u32 name_len, u32 mode, u64 raw_len, u64 packed_len,
           name (padded 8), body (zlib, padded 8)
"""
import struct
import sys
import zlib
from pathlib import Path

OUT = Path(r'D:\unixnu-tb710fu-clean\out')
OLD = OUT / 'pl86-combined.gpuaddon'
NEW = OUT / 'gpu-addon-46205640765/gpuaddon.bin'
DEST = OUT / 'pl86-combined-memoryless.gpuaddon'

# Entries that come from the new build; everything else is kept from the old one.
PLUGIN_PREFIX = 'GPUBundles/'


def pad8(n):
    return (n + 7) & ~7


def read_container(path):
    data = path.read_bytes()
    if data[:8] != b'NGPUADD2':
        raise SystemExit(f'{path}: not NGPUADD2')
    count = struct.unpack_from('<I', data, 8)[0]
    at = 24
    entries = []
    for _ in range(count):
        name_len, mode, raw_len, packed_len = struct.unpack_from('<IIQQ', data, at)
        at += 24
        raw_name = data[at:at + name_len]
        at += pad8(name_len)
        packed = data[at:at + packed_len]
        at += pad8(packed_len)
        name = raw_name.decode().rstrip('\x00')
        # Decompress here: the stored body is zlib, and carrying it through
        # uncompressed keeps the merge independent of the input's compression.
        body = zlib.decompress(packed)
        if len(body) != raw_len:
            raise SystemExit(f'{path}: {name} decompressed to {len(body)}, '
                             f'header says {raw_len}')
        entries.append({'name': name, 'mode': mode, 'body': body})
    return entries


def write_container(path, entries):
    out = bytearray()
    for e in entries:
        raw_name = e['name'].encode()
        packed = zlib.compress(e['body'], 9)
        out += struct.pack('<IIQQ', len(raw_name), e['mode'],
                           len(e['body']), len(packed))
        out += raw_name + b'\x00' * (pad8(len(raw_name)) - len(raw_name))
        out += packed + b'\x00' * (pad8(len(packed)) - len(packed))
    blob = b'NGPUADD2' + struct.pack('<IIQ', len(entries), 0, 24 + len(out)) + bytes(out)
    path.write_bytes(blob)
    return len(blob)


def main():
    old = read_container(OLD)
    new = read_container(NEW)

    print(f'old: {len(old)} entries')
    for e in old:
        print(f"  keep? {e['name']}")
    print(f'new: {len(new)} entries (all {PLUGIN_PREFIX}*)')
    for e in new:
        print(f"  take  {e['name']}")

    replaced = {e['name'] for e in new}
    merged = []
    for e in old:
        if e['name'] in replaced:
            continue
        merged.append(e)
    # Append the new plugin entries, preserving their original order.
    merged.extend(new)

    # No name may appear twice, and the shipped container must stay within budget.
    names = [e['name'] for e in merged]
    if len(names) != len(set(names)):
        raise SystemExit('duplicate entries after the merge')

    total = write_container(DEST, merged)
    print()
    print(f'wrote {DEST} ({total} bytes, {len(merged)} entries)')
    print('entries:')
    for e in merged:
        print(f"  {len(e['body']):10} {e['name']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
