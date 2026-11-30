#!/usr/bin/env bash
# Package pl122: experiment B of 2026-11-30.
#
# Question: does the memoryless->private plugin stop WindowServer from aborting
# at MetalContext.mm:983 (AddMemorylessTarget) on a kernel that is known to reach
# the desktop?
#
#   kernel   -- 46180577254 (7edd0056), the kernel that reached the desktop on
#               11-29 and again on 11-30 after the reflash. SHA 02c663e4...
#   addon    -- pl86's 13-entry container with ONLY Contents/MacOS/NativeAdrenoMetal
#               replaced by the build that carries
#               patches/adreno-metal/0002-...memoryless-attachments-become-private.patch
#               (out/pl86-combined-plugin-only.gpuaddon, built 11-30 13:03)
#   trust    -- out/pl122.trustcache = pl86.trustcache + the new plugin's two
#               CDHashes (21ccd4bd..., 63033561...) appended with the official
#               trust-append-module.py. pl86.trustcache only carries 661b9e7b.../
#               c40ca3b8..., so without this the swapped plugin would be refused
#               by the trust cache and WindowServer would exit for "no Metal
#               device" instead of testing the memoryless change.
#   args     -- byte-identical to out/pl16-46180577254-gop-frame-signed's boot_args
#               except tb710fu-gop-sample=1 is dropped. swaptest was never in that
#               package's readback, so nothing else changes.
#
# The script asserts the resulting args line before signing, so a silent change in
# package_pl16_data.py cannot contaminate the comparison.
set -euo pipefail

SCRATCH=/mnt/c/Users/baiti/.gemini/antigravity/brain/e6e35059-f62d-4cac-979b-5de0846d0f50/scratch
ROOT=/mnt/d/unixnu-tb710fu-clean

KERNEL="$ROOT/out/pl-prelink-46180577254/kernel/kernel.macho"
ADDON="$ROOT/out/pl86-combined-plugin-only.gpuaddon"
PLUGIN="$ROOT/out/plugin-compare/NativeAdrenoMetal.new"   # the exact bytes swapped into the container
TRUST="$ROOT/out/pl122.trustcache"
TAG=pl122-memoryless-plugin
RUN=46180577254
OUT="$ROOT/out/pl16-$RUN-$TAG-unsigned"

EXPECTED_ARGS='-v serial=3 debug=0x14e kt_fixed_zones=120 -no_slto_panic use_contiguous_hint=0 native-source-storage=1 native-ufs-root=1 tb710fu-cdc=1 kc-segment-release=0 tb710fu-root-partition=unixnu smp=1 armcpu-spi-ipi=1 armcpu-self-ipi=1 exec-log=1 sheng-data-persist=2 data-persist=2 apfs-boot-shim=1 disable-watchdogd=1 aks=1 aks-sls=3 no-lc=1 timebase-hz=24000000 kern.maxvnodes=65536 ml-timeout-sched-preemption=0 sched_preemption_disable_debug_mode=0 tb710fu-gop=1 offline-legacy-gop=1 offline-legacy-validate=1 offline-legacy-transfer=1 offline-legacy-pm=1 offline-legacy-phase=4 offline-legacy-register=1 offline-legacy-cpu-present=1 vsync=120 vsync-fixed=1 adsp=2 battery=1 usb-sdp-ma=2000 gpu-metal=1 gpu-power=9 gpu-addon=1 fb-half=2 text-fixup0=dyld_shared_cache_arm64e.03,5de1134,08060037,1f2003d5 tb710fu-touch=0 tb710fu-keys=1 tb710fu-gop-frame=1'

for f in "$KERNEL" "$ADDON" "$PLUGIN" "$TRUST"; do
  [ -f "$f" ] || { echo "missing $f" >&2; exit 1; }
done

echo "=== kernel (46180577254, desktop twice) ==="
echo "02c663e475e51903cb7721497a9bdd41cd3ee187fc751b45e40ed9e41078c701  expected"
sha256sum "$KERNEL"
echo "02c663e475e51903cb7721497a9bdd41cd3ee187fc751b45e40ed9e41078c701  $KERNEL" | sha256sum -c - || { echo "KERNEL HASH MISMATCH" >&2; exit 1; }

echo "=== addon (pl86 container, plugin only swapped) ==="
sha256sum "$ADDON"
head -c 8 "$ADDON" | grep -q NGPUADD2 || { echo "addon is not NGPUADD2" >&2; exit 1; }
# Container entries are compressed, so the marker is checked on the extracted plugin
# that swap-plugin-only.py placed in the container (same bytes, 21972576).
[ "$(stat -c %s "$PLUGIN")" = 21972576 ] || { echo "unexpected plugin size" >&2; exit 1; }
grep -c "memoryless textures are made private" "$PLUGIN" || { echo "plugin does not carry the memoryless build" >&2; exit 1; }
echo "=== trust cache ==="
sha256sum "$TRUST"
echo "e9950c4c0452e84ca54b27e7e3296c23216ed9f217ee18461c6e13c1ca883a9b  $TRUST" | sha256sum -c - || { echo "TRUSTCACHE HASH MISMATCH" >&2; exit 1; }

cd "$ROOT"
rm -rf "$OUT" "${OUT%-unsigned}-signed"
python3 "$SCRATCH/package_pl16_data.py" \
  --run "$RUN" \
  --kernel "$KERNEL" \
  --tag "$TAG" \
  --payload-mib 86 \
  --mem-size 0x140000000 \
  --trustcache "$TRUST" \
  --gpu-addon "$ADDON" \
  --no-live-log \
  --single-entry \
  --no-data-reset \
  --extra-args "adsp=2 battery=1 usb-sdp-ma=2000 gpu-metal=1 gpu-power=9 gpu-addon=1 fb-half=2 text-fixup0=dyld_shared_cache_arm64e.03,5de1134,08060037,1f2003d5 tb710fu-touch=0 tb710fu-keys=1 tb710fu-gop-frame=1"

echo "=== args check ==="
GOT="$(grep '^args' "$OUT/unixnu.toml" | sed 's/^args = "//; s/"$//')"
if [ "$GOT" != "$EXPECTED_ARGS" ]; then
  echo "ARGS DIFFER from the 46180577254 package (minus gop-sample):" >&2
  diff <(echo "$EXPECTED_ARGS" | tr ' ' '\n') <(echo "$GOT" | tr ' ' '\n') >&2 || true
  exit 1
fi
echo "args identical to the known-good package except gop-sample removed"
grep '^args' "$OUT/unixnu.toml"

echo "=== payload inputs ==="
cat "${OUT%-unsigned}-signed/package-readback.json" 2>/dev/null || true
