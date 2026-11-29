"""
Move the HEAD capture from the munmap arm to the mmap arm.

Observed on hardware (pl112): `TB710FU DYLDPROBE HEAD: none` on every sample while
the ring showed a clean openat -> fcntl -> mmap -> munmap cycle.

Cause: the probe bodies run from unix_syscall()'s exit path, i.e. after the call has
returned. The munmap arm therefore reads an address whose mapping was just torn
down, so copyin fails every time and head_ok stays 0.

The mmap arm has the opposite property: the mapping exists for the first time and
cannot disappear until user space asks again. A page fault there is recoverable,
whereas the munmap arm can only ever capture nothing.

Anchors in this generator are literal backslash-t sequences, not real tabs.
"""
import pathlib
import sys

P = pathlib.Path(r'D:\unixnu-tb710fu-clean\scratch\gen-0053-v7.py')
src = P.read_text(encoding='utf-8')

if 'The mmap arm sees the mapping while it' in src:
    sys.exit('capture already moved to the mmap arm')

# ---- 1. add the capture to the mmap arm -------------------------------
mmap_anchor = (r'\t\t\t    ((uint64_t)(uint32_t)uthread->uu_rval[0] | '
               r'((uint64_t)(uint32_t)uthread->uu_rval[1] << 32)));' + '\n'
               r'\t\t\tbreak;' + '\n'
               r'\t\tcase 92: /* fcntl(fd, cmd, arg) */')

if mmap_anchor not in src:
    sys.exit('mmap arm anchor not found')

mmap_new = (r'\t\t\t    ((uint64_t)(uint32_t)uthread->uu_rval[0] | '
            r'((uint64_t)(uint32_t)uthread->uu_rval[1] << 32)));' + '\n'
            r'\t\t\t{' + '\n'
            r'\t\t\t\tuint64_t mp = (uint64_t)(uint32_t)uthread->uu_rval[0] |' + '\n'
            r'\t\t\t\t    ((uint64_t)(uint32_t)uthread->uu_rval[1] << 32);' + '\n'
            r'\t\t\t\tuint8_t head[32];' + '\n'
            r'' + '\n'
            r'\t\t\t\t/* These bodies run after the syscall returns, so the munmap' + '\n'
            r'\t\t\t\t * arm reads an address that has just been unmapped and copyin' + '\n'
            r'\t\t\t\t * always fails there (HEAD none on every sample). The mmap arm' + '\n'
            r'\t\t\t\t * sees the mapping while it is live. */' + '\n'
            r'\t\t\t\tif (mp && copyin((user_addr_t)mp, head,' + '\n'
            r'\t\t\t\t    sizeof(head)) == 0) {' + '\n'
            r'\t\t\t\t\tfor (uint32_t k = 0; k < sizeof(head); ++k) {' + '\n'
            r'\t\t\t\t\t\ttb710fu_dyld_probe_head[k] = head[k];' + '\n'
            r'\t\t\t\t\t}' + '\n'
            r'\t\t\t\t\ttb710fu_dyld_probe_head_ok = 1;' + '\n'
            r'\t\t\t\t} else {' + '\n'
            r'\t\t\t\t\ttb710fu_dyld_probe_head_ok = 0;' + '\n'
            r'\t\t\t\t}' + '\n'
            r'\t\t\t}' + '\n'
            r'\t\t\tbreak;' + '\n'
            r'\t\tcase 92: /* fcntl(fd, cmd, arg) */')

src = src.replace(mmap_anchor, mmap_new, 1)
print('capture added to the mmap arm')

# ---- 2. remove the capture from the munmap arm -----------------------
mun_block_start = (r'\t\t\t{' + '\n'
                   r'\t\t\t\tuint64_t ua = (uint64_t)uthread->uu_arg[0];' + '\n')

if mun_block_start not in src:
    sys.exit('munmap capture block not found')

start = src.index(mun_block_start)
tail = (r'\t\t\t\t\ttb710fu_dyld_probe_head_ok = 0;' + '\n'
        r'\t\t\t\t}' + '\n'
        r'\t\t\t}' + '\n'
        r'\t\t\tbreak;' + '\n')
end = src.index(tail, start) + len(tail)

src = src[:start] + (r'\t\t\tbreak;' + '\n') + src[end:]
print('capture removed from the munmap arm')

P.write_text(src, encoding='utf-8')

# ---- report -----------------------------------------------------------
import re
n_head = len(re.findall(r'tb710fu_dyld_probe_head_ok = 1', src))
print(f'capture sites now: {n_head} (expect 1)')
if n_head != 1:
    sys.exit(f'unexpected capture site count {n_head}')
for i, line in enumerate(src.split('\n'), 1):
    s = line.strip()
    if 'copyin((user_addr_t)' in s:
        print(f'  line {i}: {s[:78]}')
