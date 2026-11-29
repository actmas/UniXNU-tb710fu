#!/usr/bin/env bash
# Package pl114: the pl112 kernel (known to reach the kernel: it got through
# dyld/openat/fcntl/mmap probing on hardware) together with the new GPU addon that
# carries the memoryless fix.
#
# Why not pl113: that kernel came from a436ba3+14 commits, and 188b6d9 onward is
# roughly 968 lines of GPT diagnostic code in Tb710fuGpuClient.cpp (299),
# GopDisplaySupport.cpp (352), Tb710fuGpuCore.cpp (140) and others that has never
# run on the tablet. pl113 booted to UEFI and then reset before CDC came up, so the
# variable to remove is that unproven code, not the addon.
#
# pl112 already contains Tb710fuGpuAccelerator, NativeAdrenoMetal and gpu-metal, and
# the addon speaks the same NativeAdreno ABI v2 (that header last changed in
# ebdd42d, before pl112), so the pair is compatible by construction.
set -euo pipefail

SCRATCH=/mnt/c/Users/baiti/.gemini/antigravity/brain/e6e35059-f62d-4cac-979b-5de0846d0f50/scratch
ROOT=/mnt/d/unixnu-tb710fu-clean

# uses the merged container: pl86 firmware+bootshim with the fixed plugin
KERNEL="$ROOT/out/pl112/kernel.macho"
ADDON="$ROOT/out/pl86-combined-memoryless.gpuaddon"

for f in "$KERNEL" "$ADDON"; do
  [ -f "$f" ] || { echo "missing $f" >&2; exit 1; }
done
head -c 8 "$ADDON" | grep -q NGPUADD2 || { echo "addon is not NGPUADD2" >&2; exit 1; }

echo "=== kernel (pl112) ==="
sha256sum "$KERNEL"
echo "=== addon (carries memoryless fix) ==="
sha256sum "$ADDON"

cd "$ROOT"
python3 "$SCRATCH/package_pl16_data.py" \
  --run 46125126722 \
  --kernel "$KERNEL" \
  --tag pl114-pl112-kernel-new-addon \
  --payload-mib 86 \
  --mem-size 0x140000000 \
  --trustcache "$ROOT/out/pl86.trustcache" \
  --gpu-addon "$ADDON" \
  --live-checkpoints \
  --single-entry \
  --no-data-reset \
  --extra-args "adsp=2 battery=1 usb-sdp-ma=2000 gpu-metal=1 gpu-power=9 gpu-addon=1 gpu-bundle-system=1 fb-half=2"
