#!/usr/bin/env python3
"""compare-payloads.py VENDOR_BOOT_A VENDOR_BOOT_B

Extract the vendor_ramdisk (the UniXNU payload FAT) from two Android vendor_boot v4
images, walk every file in both FAT volumes with mtools, hash each file, and print
what differs. Used on 2026-11-30 to find why out/pl16-46180577254-pl122-memoryless-plugin-signed
freezes before CDC while the 11-29 package built from the same kernel boots.
"""
import hashlib
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


def align(x, page):
    return (x + page - 1) // page * page


def payload_from_vendor_boot(path: Path) -> bytes:
    vb = path.read_bytes()
    magic, ver, page, _, _, rsize = struct.unpack_from('<8s5I', vb, 0)
    assert magic == b'VNDRBOOT' and ver == 4 and page == 4096, (magic, ver, page)
    _, _, hdr_size, _, _ = struct.unpack_from('<I16sIIQ', vb, 2076)
    rtab_size, rtab_num, _, _ = struct.unpack_from('<4I', vb, 2112)
    assert rtab_num == 1
    off = align(hdr_size, page)
    return vb[off:off + rsize]


def walk(img: Path):
    """Return {path: sha256} for every file under ::/EFI recursively."""
    out = {}

    def visit(dirpath):
        listing = subprocess.run(['mdir', '-i', str(img), '-b', dirpath],
                                 capture_output=True, text=True, check=True).stdout
        for name in [l.strip() for l in listing.splitlines() if l.strip()]:
            full = name if name.startswith('::/') else f'{dirpath}/{name}'
            if full.endswith('/'):
                visit(full)
                continue
            probe = subprocess.run(['mtype', '-i', str(img), full], capture_output=True)
            if probe.returncode == 0:
                out[full] = hashlib.sha256(probe.stdout).hexdigest(), len(probe.stdout)
            else:
                print(f'  cannot read {full}: {probe.stderr.decode(errors="replace").strip()}', file=sys.stderr)
    visit('::/EFI')
    return out


def main():
    a_path, b_path = (Path(p) for p in sys.argv[1:3])
    with tempfile.TemporaryDirectory() as td:
        a_img = Path(td) / 'a.img'
        b_img = Path(td) / 'b.img'
        a_img.write_bytes(payload_from_vendor_boot(a_path))
        b_img.write_bytes(payload_from_vendor_boot(b_path))
        print(f'A payload {a_img.stat().st_size} B   B payload {b_img.stat().st_size} B')
        a, b = walk(a_img), walk(b_img)
        print(f'A files={len(a)}  B files={len(b)}')
        for k in sorted(set(a) | set(b)):
            if k not in a:
                print(f'ONLY-B  {k}  {b[k][1]} B')
            elif k not in b:
                print(f'ONLY-A  {k}  {a[k][1]} B')
            elif a[k][0] != b[k][0]:
                print(f'DIFF    {k}  A={a[k][1]} B={b[k][1]}  {a[k][0][:12]} -> {b[k][0][:12]}')
        same = sum(1 for k in a if k in b and a[k][0] == b[k][0])
        print(f'identical files: {same}')


if __name__ == '__main__':
    main()
