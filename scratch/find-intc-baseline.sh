#!/usr/bin/env bash
# Which vendor_boot in the packaging baseline carries /intc in its payload ADT?
set -euo pipefail
cd /mnt/d/unixnu-tb710fu-clean
T=out/adt-compare; mkdir -p "$T"
B=out/live-checkpoints-44883138301-cdc-async-signed
python3 - "$B/vendor_boot.img" "$B/vendor_boot.img.orig-9cf7c32" <<'EOF'
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location('cp', 'scratch/compare-payloads.py')
cp = importlib.util.module_from_spec(spec); spec.loader.exec_module(cp)
for i, p in enumerate(sys.argv[1:]):
    Path(f'out/adt-compare/src{i}_payload.img').write_bytes(cp.payload_from_vendor_boot(Path(p)))
    print(f'src{i} = {p}')
EOF
for i in 0 1; do
  mtype -i "$T/src${i}_payload.img" ::/EFI/UniXNU/Payloads/kernel.macho.adt > "$T/src${i}.adt"
  echo "--- src$i ADT $(stat -c %s "$T/src${i}.adt") B sha $(sha256sum "$T/src${i}.adt" | cut -c1-16)  intc: $(python3 scratch/dump-adt.py "$T/src${i}.adt" | grep -c 'NODE intc' || true)"
  echo "    vbmeta beside it: $(sha256sum "$B/vbmeta.img" "$B/vbmeta.img.orig" | cut -c1-16 | tr '\n' ' ')"
done
echo '=== payload file lists ==='
for i in 0 1; do echo "--- src$i"; mdir -i "$T/src${i}_payload.img" ::/EFI/UniXNU/Payloads/ | grep -v '^ ' | sed 's/  */ /g'; done
echo '=== signing whitelist ==='
grep -n -A12 'SOURCE_IMAGE_BASELINES' tools/sign_kernel_probe_pair.py | head -40
echo '=== vbmeta hashes ==='
sha256sum "$B/vbmeta.img" "$B/vbmeta.img.orig"
