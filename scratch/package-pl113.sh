#!/usr/bin/env bash
# Package the kernel that carries the memoryless fix together with the GPU addon
# that carries the matching plugin.
#
# The addon was built from the same commit as this kernel, so the NativeAdreno ABI
# v2 wire format on both sides comes from one revision of
# package/Tb710fuGpu/Tb710fuGpuNativeAddonABI.h. That removes the only coupling
# between kernel and plugin and is why the pair is flashed together.
#
# Boot arguments keep the GPU group that reached bring-up stage 9/9 on hardware
# (pl105) and add gpu-addon=1 so the payload is installed, which is what the addon
# report lists as its expected arguments.
set -euo pipefail

SCRATCH=/mnt/c/Users/baiti/.gemini/antigravity/brain/e6e35059-f62d-4cac-979b-5de0846d0f50/scratch
ROOT=/mnt/d/unixnu-tb710fu-clean

RUN="${1:?usage: package-pl113.sh <kernel-run-id> <addon-run-id>}"
ADDON_RUN="${2:?usage: package-pl113.sh <kernel-run-id> <addon-run-id>}"

KERNEL="$ROOT/out/pl113/kernel.macho"
ADDON="$ROOT/out/gpu-addon-$ADDON_RUN/gpuaddon.bin"

for f in "$KERNEL" "$ADDON"; do
  [ -f "$f" ] || { echo "missing $f" >&2; exit 1; }
done
head -c 8 "$ADDON" | grep -q NGPUADD2 || { echo "addon is not NGPUADD2" >&2; exit 1; }

cd "$ROOT"
python3 "$SCRATCH/package_pl16_data.py" \
  --run "$RUN" \
  --kernel "$KERNEL" \
  --tag pl113-memoryless \
  --payload-mib 86 \
  --mem-size 0x140000000 \
  --trustcache "$ROOT/out/pl86.trustcache" \
  --gpu-addon "$ADDON" \
  --live-checkpoints \
  --single-entry \
  --no-data-reset \
  --extra-args "adsp=2 battery=1 usb-sdp-ma=2000 gpu-metal=1 gpu-power=9 gpu-addon=1 gpu-bundle-system=1 fb-half=2"

echo "=== args ==="
grep '^args' "$ROOT/out/pl16-$RUN-pl113-memoryless-unsigned/unixnu.toml"
