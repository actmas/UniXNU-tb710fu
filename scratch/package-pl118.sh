#!/usr/bin/env bash
# Package pl118: the kernel with 0054's mapping sampler, plus the ORIGINAL pl86
# addon.
#
# Why the original addon: every image built with my merged container lost CDC, and
# the only entry-level difference was the plugin/turnip pair. The GPU work is not
# the current bottleneck anyway -- pl112 already reports AGXAccelerator
# registered=1 while launchd sits at thr=1 with no children -- so this image exists
# to read the dyld sampler, not to test the plugin. Keeping the addon byte-identical
# to a container that has booted removes it as a variable.
set -euo pipefail

SCRATCH=/mnt/c/Users/baiti/.gemini/antigravity/brain/e6e35059-f62d-4cac-979b-5de0846d0f50/scratch
ROOT=/mnt/d/unixnu-tb710fu-clean

KERNEL="$ROOT/out/pl118/kernel.macho"
ADDON="$ROOT/out/pl86-combined.gpuaddon"

for f in "$KERNEL" "$ADDON"; do
  [ -f "$f" ] || { echo "missing $f" >&2; exit 1; }
done

echo "=== kernel pl118 (has 0054 sampler) ==="
sha256sum "$KERNEL"
echo "=== addon pl86 original (known to boot) ==="
sha256sum "$ADDON"

cd "$ROOT"
python3 "$SCRATCH/package_pl16_data.py" \
  --run 46266682813 \
  --kernel "$KERNEL" \
  --tag pl118-dyld-sampler \
  --payload-mib 86 \
  --mem-size 0x140000000 \
  --trustcache "$ROOT/out/pl86.trustcache" \
  --gpu-addon "$ADDON" \
  --live-checkpoints \
  --single-entry \
  --no-data-reset \
  --extra-args "adsp=2 battery=1 usb-sdp-ma=2000 gpu-metal=1 gpu-power=9 gpu-addon=1 fb-half=2"
