#!/usr/bin/env python3
"""cdhash.py MACHO ... : compute the CodeDirectory hash (CDHash, SHA-256 variant)
of each embedded signature and check LC_CODE_SIGNATURE spans to end of file.

If the CDHash printed here is not the one in the owner trust cache, AMFI refuses
the image before any code runs, whatever the plugin itself does.
"""
import hashlib
import struct
import sys
from pathlib import Path

CSMAGIC_EMBEDDED_SIGNATURE = 0xfade0cc0
CSMAGIC_CODEDIRECTORY = 0xfade0c02


def cdhash(path):
    b = Path(path).read_bytes()
    ncmds = struct.unpack_from('<I', b, 16)[0]
    off = 32
    dataoff = datasize = None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', b, off)
        if cmd == 0x1d:
            dataoff, datasize = struct.unpack_from('<II', b, off + 8)
        off += size
    if dataoff is None:
        return None, 'no LC_CODE_SIGNATURE'
    note = 'spans to EOF' if dataoff + datasize == len(b) else f'GAP {len(b) - dataoff - datasize} B'
    sb = b[dataoff:dataoff + datasize]
    magic, length, count = struct.unpack_from('>III', sb, 0)
    if magic != CSMAGIC_EMBEDDED_SIGNATURE:
        return None, 'bad SuperBlob magic'
    for i in range(count):
        typ, off2 = struct.unpack_from('>II', sb, 12 + 8 * i)
        bmagic, blen = struct.unpack_from('>II', sb, off2)
        if bmagic == CSMAGIC_CODEDIRECTORY:
            version, = struct.unpack_from('>I', sb, off2 + 8)
            hashOffset, identOffset, nSpecial, nCode, codeLimit = struct.unpack_from('>IIIII', sb, off2 + 12)
            hashSize, hashType, platform, pageSize = struct.unpack_from('>BBBB', sb, off2 + 32)
            hash_type = {1: 'SHA1', 2: 'SHA256', 3: 'SHA256_TRUNCATED', 4: 'SHA384'}.get(hashType, hashType)
            cd = sb[off2:off2 + blen]
            # CDHash is the first 20 bytes of SHA-256 over the whole CodeDirectory blob
            # (checked against scripts/build-tb710fu-gpu-addon.py report.json on 2026-11-30:
            # pl86 plugin -> 661b9e7b..., memoryless plugin -> 63033561...).
            cdh = hashlib.sha256(cd).hexdigest()[:40] if version >= 0x20400 else hashlib.sha1(cd).hexdigest()[:40]
            return cdh, f'CodeDirectory v{version:#x}, {blen} B, signature {note}'
    return None, 'no CodeDirectory'


for p in sys.argv[1:]:
    h, note = cdhash(p)
    print(f'{p}\n  CDHash={h}\n  {note}')
