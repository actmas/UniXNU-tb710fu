"""
Build a 0054 variant that keeps everything except the syscall-entry sampler.

The clean experiment in round 98 tied the CDC loss to 0054: pl118 paired a kernel
with 0054 and the byte-identical pl86 addon, and lost CDC, while pl112 (same addon,
no 0054) kept it. That leaves 0054 as the only kernel-side variable, but 0054 does
three separable things:

  1. include <sys/mman.h>                          (needed only by the sampler)
  2. head_status + probe_mapping + probe_sample()  (the sampler itself)
  3. an sc_enter hook that calls probe_sample()    (runs on EVERY syscall entry)
  4. rewrite of the mmap/munmap arms to SYS_* and address recording
  5. sleh.c: richer panic string under DEVELOPMENT||DEBUG (only on a fault)

Item 3 is the one that smells: it executes on the entry path of every syscall,
including pid 1's earliest ones, and probe_sample() does an
__atomic_compare_exchange_n on an int32_t.

So this script emits 0054-sleh-only.patch: hunk 5 alone, plus nothing else. If that
image boots and keeps CDC, the fault is in the sampler path; if it does not, the
regression is not where I think it is.

The patch is rebuilt from the original by selecting hunks by their header line, so
the emitted text is the original bytes -- no hand editing of body lines.
"""
import pathlib
import sys

SRC = pathlib.Path(r'D:\unixnu-tb710fu-clean\patches\xnu')
ORIG = SRC / '0054-tb710fu-startup-fault-evidence.patch'
DEST = SRC / '0054-sleh-only.patch'


def split_file_patches(text):
    """Return {path: (header_lines, [hunk_text, ...])} for one diff-file section."""
    out = {}
    cur_path = None
    cur_header = []
    cur_hunks = []
    lines = text.split('\n')
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith('diff --git '):
            if cur_path:
                out[cur_path] = (cur_header, cur_hunks)
            parts = line.split()
            cur_path = parts[3][2:]           # strip the b/ prefix
            cur_header = [line]
            cur_hunks = []
            i += 1
            # copy index/---/+++ lines up to the first @@
            while i < len(lines) and not lines[i].startswith('@@'):
                if lines[i].startswith('diff --git '):
                    break
                cur_header.append(lines[i])
                i += 1
            continue
        if line.startswith('@@'):
            hunk = [line]
            i += 1
            while i < len(lines) and not lines[i].startswith('@@') \
                    and not lines[i].startswith('diff --git '):
                hunk.append(lines[i])
                i += 1
            cur_hunks.append('\n'.join(hunk))
            continue
        i += 1
    if cur_path:
        out[cur_path] = (cur_header, cur_hunks)
    return out


def main():
    text = ORIG.read_text()
    sections = split_file_patches(text)
    print(f'{ORIG.name}: {len(sections)} file sections')
    for path, (hdr, hunks) in sections.items():
        print(f'  {path}: {len(hunks)} hunks')

    if 'osfmk/arm64/sleh.c' not in sections:
        sys.exit('sleh.c section missing')

    header, hunks = sections['osfmk/arm64/sleh.c']
    if len(hunks) != 1:
        sys.exit(f'expected 1 hunk for sleh.c, found {len(hunks)}')

    body = '\n'.join(header) + '\n' + hunks[0] + '\n'
    DEST.write_text(body)
    print(f'\nwrote {DEST} ({len(body)} bytes, sleh.c only)')
    print('--- content ---')
    print(body)
    return 0


if __name__ == '__main__':
    sys.exit(main())
