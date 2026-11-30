#!/usr/bin/env bash
# Diff the kernel ADT inside the working 11-29 image against the one pl122 was packaged with.
set -euo pipefail
cd /mnt/d/unixnu-tb710fu-clean
T=out/adt-compare
rm -rf "$T"; mkdir -p "$T"
python3 - <<'EOF'
import importlib.util
from pathlib import Path
spec = importlib.util.spec_from_file_location('cp', 'scratch/compare-payloads.py')
cp = importlib.util.module_from_spec(spec); spec.loader.exec_module(cp)
Path('out/adt-compare/a_payload.img').write_bytes(
    cp.payload_from_vendor_boot(Path('out/pl16-46180577254-gop-frame-signed/vendor_boot.img')))
EOF
mtype -i "$T/a_payload.img" ::/EFI/UniXNU/Payloads/kernel.macho.adt > "$T/a.adt"
cp out/pl16-46180577254-pl122-memoryless-plugin-unsigned/kernel.macho.adt "$T/b.adt"
python3 scratch/dump-adt.py "$T/a.adt" > "$T/a.txt"
python3 scratch/dump-adt.py "$T/b.adt" > "$T/b.txt"
wc -c "$T/a.adt" "$T/b.adt"
wc -l "$T/a.txt" "$T/b.txt"
echo '=== diff (a = working 11-29 image, b = pl122) ==='
diff "$T/a.txt" "$T/b.txt" || true
