"""Check whether the GPU addon actually landed in the packaged vendor_boot.

pl113 booted to UEFI and then reset without ever bringing up CDC, so the first
question is whether the payload the image was supposed to carry is even inside it.
pl112 is compared as the control: it reached the kernel.

The packager copies the addon into the FAT image at
::/EFI/UniXNU/Payloads/kernel.macho.gpuaddon, and the FAT is not compressed, so a
plain byte search for the name and for the NGPUADD2 magic is enough.
"""
import pathlib
import sys

OUT = pathlib.Path(r'D:\unixnu-tb710fu-clean\out')

CASES = [
    ('pl113', OUT / 'pl16-46207925277-pl113-memoryless-signed/vendor_boot.img'),
    ('pl112', OUT / 'pl16-46125126722-pl112-head-signed/vendor_boot.img'),
]

NEEDLES = [b'kernel.macho.gpuaddon', b'NGPUADD2', b'kernel.macho']


def main():
    for label, path in CASES:
        if not path.is_file():
            print(f'{label}: missing {path}')
            continue
        data = path.read_bytes()
        print(f'{label}: {path.name} {len(data)} bytes')
        for needle in NEEDLES:
            positions = []
            start = 0
            while True:
                i = data.find(needle, start)
                if i < 0:
                    break
                positions.append(i)
                start = i + 1
                if len(positions) >= 4:
                    break
            shown = ', '.join(hex(p) for p in positions) if positions else 'none'
            print(f'  {needle.decode():26} count>={len(positions)} at {shown}')
        print()

    # The addon the packager was given, for a size comparison against what is inside.
    addon = OUT / 'gpu-addon-46205640765/gpuaddon.bin'
    if addon.is_file():
        blob = addon.read_bytes()
        print(f'addon given to the packager: {len(blob)} bytes, '
              f'magic={blob[:8].decode(errors="replace")}')
        target = CASES[0][1]
        if target.is_file():
            inside = target.read_bytes().find(blob[:4096])
            print(f'  first 4 KiB of the addon found in pl113 at: '
                  f'{hex(inside) if inside >= 0 else "NOT FOUND"}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
