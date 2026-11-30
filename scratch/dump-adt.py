#!/usr/bin/env python3
"""dump-adt.py ADT ... : print every node path and property (name, length) of an
Apple device tree produced by package_pl16_data.py, so two ADTs can be diffed as text.

    python3 scratch/dump-adt.py a.adt > a.txt; python3 scratch/dump-adt.py b.adt > b.txt; diff a.txt b.txt
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import check_adt_identity as cai  # noqa: E402  (provides read_nodes)


def dump(node, prefix='/'):
    props, kids = node
    for k, v in props:
        val = v.hex() if len(v) <= 8 else f'<{len(v)} B>'
        print(f'{prefix}  {k} = {val}')
    for c in kids:
        print(f'{prefix}NODE {cai.name_of(c)}')
        dump(c, prefix + '  ')


for arg in sys.argv[1:]:
    tree = cai.read_nodes(Path(arg).read_bytes())
    print(f'=== {arg} ===')
    dump(tree)
