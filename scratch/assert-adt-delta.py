#!/usr/bin/env python3
"""assert-adt-delta.py ADT_NEW ADT_OLD

Fail unless the only differences between the two kernel ADTs are the ones the
2026-11-29 packaging-baseline swap removed:
  * ADT_NEW gains the /arm-io/intc node (arm,gic-v3, redistributor-stride, reg)
  * /arm-io/ranges parent address is 0x17_00000000 in ADT_NEW, 0x01_00000000 in ADT_OLD
Everything else must be identical, so a package built from ADT_NEW differs from the
package built from ADT_OLD by exactly one variable: the GIC description.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import check_adt_identity as cai  # noqa: E402


def flatten(node, prefix='/'):
    props, kids = node
    out = [f'{prefix}{k} = {v.hex() if len(v) <= 64 else f"<{len(v)} B>"}' for k, v in props]
    for c in kids:
        out.append(f'{prefix}NODE {cai.name_of(c)}')
        out += flatten(c, prefix + '  ')
    return out


def main():
    new, old = (flatten(cai.read_nodes(Path(p).read_bytes())) for p in sys.argv[1:3])
    only_new = [l for l in new if l not in old]
    only_old = [l for l in old if l not in new]
    print('only in NEW:')
    for l in only_new:
        print('  ' + l)
    print('only in OLD:')
    for l in only_old:
        print('  ' + l)

    def body(line):
        # '/    name = ...' -> 'name = ...'
        return line.split('/', 1)[1].strip() if '/' in line else line.strip()

    ok = True
    for l in only_new:
        s = body(l)
        if s.startswith('NODE intc') or s.startswith('name = 696e74636300') or 'intc' in s and 'NODE' in s:
            continue
        if s.startswith('name = 696e746300'):
            continue
        if s.startswith('compatible = 61726d2c6769632d763300'):
            continue
        if s.startswith('#interrupt-cells = 03000000'):
            continue
        if s.startswith('interrupt-controller'):
            continue
        if s.startswith('redistributor-stride = 0000040000000000'):
            continue
        if s.startswith('reg = 0000100000000000000001000000000000001800000000000000200000000000'):
            continue
        if s.startswith('ranges = 000000000000000000000017000000000000000100000000'):
            continue
        print(f'UNEXPECTED extra line in NEW: {l}')
        ok = False
    stripped = [body(l) for l in only_old]
    if stripped != ['ranges = 000000000000000000000001000000000000000100000000']:
        print('UNEXPECTED lines only in OLD')
        ok = False
    print('ADT_DELTA_OK' if ok else 'ADT_DELTA_FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
