#!/usr/bin/env python3
"""intc-regs.py ADT ... : print the raw /arm-io ranges and /arm-io/intc reg of each ADT and
decode them as (offset, size) pairs, so the GICR window can be compared with the kernel's
per-CPU redistributor walk (ArmCpu.cpp `offset + 0x20000 <= redistSize`) and with other
SM8650 ports (UniXNU-zorn uses GICR 0x17180000/0x200000).

    python3 scratch/intc-regs.py out/adt-compare/a.adt out/adt-compare/b.adt
"""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import check_adt_identity as cai  # noqa: E402  (provides read_nodes, name_of)

STRIDE = 0x40000


def find(node, *path):
    for name in path:
        hit = [c for c in node[1] if cai.name_of(c) == name]
        if len(hit) != 1:
            return None
        node = hit[0]
    return node


for arg in sys.argv[1:]:
    raw = Path(arg).read_bytes()
    print(f'=== {arg} ({len(raw)} B) ===')
    arm_io = find(cai.read_nodes(raw), 'arm-io')
    props = dict(arm_io[0])
    bus = struct.unpack('<3Q', props['ranges'])
    print(f'arm-io ranges  = {props["ranges"].hex()}  child={bus[0]:#x} parent={bus[1]:#x} size={bus[2]:#x}')
    intc = find(arm_io, 'intc')
    if intc is None:
        print('arm-io/intc    = ABSENT')
        continue
    ip = dict(intc[0])
    reg = struct.unpack('<4Q', ip['reg'])
    print(f'intc reg       = {ip["reg"].hex()}')
    print(f'  GICD off={reg[0]:#x} size={reg[1]:#x} -> phys {bus[1] + reg[0] - bus[0]:#x}')
    print(f'  GICR off={reg[2]:#x} size={reg[3]:#x} -> phys {bus[1] + reg[2] - bus[0]:#x}')
    stride = struct.unpack('<Q', ip['redistributor-stride'])[0]
    reachable = 0
    off = 0
    while off + 0x20000 <= reg[3]:
        reachable += 1
        off += stride
    print(f'  redistributor-stride={stride:#x}; frames the ArmCpu walk can reach: {reachable} '
          f'(needs 0x{stride * 7 + 0x20000:x} for 8 CPUs)')
