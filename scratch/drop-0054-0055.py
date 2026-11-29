"""
Emit a series file without 0054 and 0055, to isolate them in one build.

pl118 lost CDC; pl112 kept it. Between a436ba3 (pl112) and 0e7e90b (pl118) there
are 44 commits, and the series file gained exactly two entries:

    0054-tb710fu-startup-fault-evidence.patch
    0055-tb710fu-windowserver-abort-owner.patch

Everything else in that span touches package/ (968 lines across 10 files) but not
the patch series. So the kernel-side variables are just those two patches, and
removing both while keeping the package changes answers whether either is
responsible -- without needing to rebuild an old tree.

If this image keeps CDC, the regression is in 0054 or 0055. If it still loses CDC,
the package changes are responsible and the patches are cleared.

Only the series file is rewritten; 0053 stays, because 0054 builds on its symbols
and removing it would change more than one thing.
"""
import pathlib
import sys

SERIES = pathlib.Path(r'D:\unixnu-tb710fu-clean\patches\xnu\series')
BACKUP = pathlib.Path(r'D:\unixnu-tb710fu-clean\patches\xnu\series.full')

DROP = (
    '0054-tb710fu-startup-fault-evidence.patch',
    '0055-tb710fu-windowserver-abort-owner.patch',
)


def main():
    lines = [l.rstrip('\n') for l in SERIES.read_text().splitlines()]
    if not BACKUP.exists():
        BACKUP.write_text('\n'.join(lines) + '\n')
        print(f'backed up full series to {BACKUP.name} ({len(lines)} entries)')
    else:
        print(f'{BACKUP.name} already present, leaving it alone')

    kept, dropped = [], []
    for line in lines:
        if line.strip() in DROP:
            dropped.append(line.strip())
        else:
            kept.append(line)

    if len(dropped) != len(DROP):
        sys.exit(f'expected to drop {len(DROP)} entries, dropped {len(dropped)}: {dropped}')

    SERIES.write_text('\n'.join(kept) + '\n')
    print(f'series now {len(kept)} entries (was {len(lines)})')
    for name in dropped:
        print(f'  dropped {name}')
    print('\ntail:')
    for line in kept[-5:]:
        print(f'  {line}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
