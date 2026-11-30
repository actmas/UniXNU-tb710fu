#!/usr/bin/env bash
# Package pl123: pl122 rebuilt with the GIC node restored in the kernel ADT.
#
# Finding (2026-11-30): every image packaged since pl113 (11-29 08:55) was built
# from the a07f2549 baseline vendor_boot whose ADT has no /arm-io/intc. UniXNU's
# ArmCpu::mapGic() (drivers/ArmCpu/ArmCpu.cpp:345) returns false without that node,
# so the kernel ran with no GIC, no interrupts, and CDC never enumerated. That is
# the common factor behind pl113..pl122 "progress bar frozen, no COM5" -- not the
# kernel, not the addon, not 0054, not the boot-args.
#
# pl123 therefore repeats experiment B with ONE variable changed against pl122:
#   kernel   -- 46180577254 (7edd0056), unchanged, hash asserted
#   addon    -- pl86 container with only NativeAdrenoMetal swapped (memoryless fix), unchanged
#   trust    -- out/pl122.trustcache, unchanged, hash asserted
#   args     -- identical to the pl122 line (== 46180577254 package minus gop-sample)
#   ADT      -- taken from vendor_boot.img.orig-9cf7c32 (the base of every CDC-working
#               pl16..pl112 image) instead of a07f2549. Signing still uses the
#               whitelisted a07f2549 pair; header/dtb/ramdisk-table/bootconfig are
#               byte-identical between the two baselines and vroot is identical too.
# scratch/assert-adt-delta.py proves the ADT differs from pl122's only by the GIC node
# and arm-io/ranges, so nothing else rides along.
set -euo pipefail

SCRATCH=/mnt/c/Users/baiti/.gemini/antigravity/brain/e6e35059-f62d-4cac-979b-5de0846d0f50/scratch
ROOT=/mnt/d/unixnu-tb710fu-clean

KERNEL="$ROOT/out/pl-prelink-46180577254/kernel/kernel.macho"
ADDON="$ROOT/out/pl86-combined-plugin-only.gpuaddon"
PLUGIN="$ROOT/out/plugin-compare/NativeAdrenoMetal.new"
TRUST="$ROOT/out/pl122.trustcache"
ADT_VENDOR="$ROOT/out/live-checkpoints-44883138301-cdc-async-signed/vendor_boot.img.orig-9cf7c32"
TAG=pl123-memoryless-plugin-gic
RUN=46180577254
OUT="$ROOT/out/pl16-$RUN-$TAG-unsigned"
PL122="$ROOT/out/pl16-$RUN-pl122-memoryless-plugin-unsigned"

EXPECTED_ARGS='-v serial=3 debug=0x14e kt_fixed_zones=120 -no_slto_panic use_contiguous_hint=0 native-source-storage=1 native-ufs-root=1 tb710fu-cdc=1 kc-segment-release=0 tb710fu-root-partition=unixnu smp=1 armcpu-spi-ipi=1 armcpu-self-ipi=1 exec-log=1 sheng-data-persist=2 data-persist=2 apfs-boot-shim=1 disable-watchdogd=1 aks=1 aks-sls=3 no-lc=1 timebase-hz=24000000 kern.maxvnodes=65536 ml-timeout-sched-preemption=0 sched_preemption_disable_debug_mode=0 tb710fu-gop=1 offline-legacy-gop=1 offline-legacy-validate=1 offline-legacy-transfer=1 offline-legacy-pm=1 offline-legacy-phase=4 offline-legacy-register=1 offline-legacy-cpu-present=1 vsync=120 vsync-fixed=1 adsp=2 battery=1 usb-sdp-ma=2000 gpu-metal=1 gpu-power=9 gpu-addon=1 fb-half=2 text-fixup0=dyld_shared_cache_arm64e.03,5de1134,08060037,1f2003d5 tb710fu-touch=0 tb710fu-keys=1 tb710fu-gop-frame=1'

for f in "$KERNEL" "$ADDON" "$PLUGIN" "$TRUST" "$ADT_VENDOR" "$PL122/kernel.macho.adt"; do
  [ -f "$f" ] || { echo "missing $f" >&2; exit 1; }
done

echo "=== kernel (46180577254, desktop twice) ==="
echo "02c663e475e51903cb7721497a9bdd41cd3ee187fc751b45e40ed9e41078c701  $KERNEL" | sha256sum -c - || { echo "KERNEL HASH MISMATCH" >&2; exit 1; }

echo "=== addon (pl86 container, plugin only swapped) ==="
head -c 8 "$ADDON" | grep -q NGPUADD2 || { echo "addon is not NGPUADD2" >&2; exit 1; }
[ "$(stat -c %s "$PLUGIN")" = 21972576 ] || { echo "unexpected plugin size" >&2; exit 1; }
grep -c "memoryless textures are made private" "$PLUGIN" || { echo "plugin does not carry the memoryless build" >&2; exit 1; }
echo "addon sha256: $(sha256sum "$ADDON" | cut -c1-16)  (pl122 used the same file)"

echo "=== trust cache ==="
echo "e9950c4c0452e84ca54b27e7e3296c23216ed9f217ee18461c6e13c1ca883a9b  $TRUST" | sha256sum -c - || { echo "TRUSTCACHE HASH MISMATCH" >&2; exit 1; }

echo "=== ADT base (9cf7c32, carries /arm-io/intc) ==="
echo "9cf7c3213af4b641f37708093219d1440a71f94a732b0518afceb9c24f19e7ef  $ADT_VENDOR" | sha256sum -c - || { echo "ADT BASELINE HASH MISMATCH" >&2; exit 1; }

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
  --adt-vendor "$ADT_VENDOR" \
  --no-live-log \
  --single-entry \
  --no-data-reset \
  --extra-args "adsp=2 battery=1 usb-sdp-ma=2000 gpu-metal=1 gpu-power=9 gpu-addon=1 fb-half=2 text-fixup0=dyld_shared_cache_arm64e.03,5de1134,08060037,1f2003d5 tb710fu-touch=0 tb710fu-keys=1 tb710fu-gop-frame=1"

echo "=== args check (must equal pl122) ==="
GOT="$(grep '^args' "$OUT/unixnu.toml" | sed 's/^args = "//; s/"$//')"
PL122_ARGS="$(grep '^args' "$PL122/unixnu.toml" | sed 's/^args = "//; s/"$//')"
if [ "$GOT" != "$EXPECTED_ARGS" ] || [ "$GOT" != "$PL122_ARGS" ]; then
  echo "ARGS DIFFER from pl122:" >&2
  diff <(echo "$PL122_ARGS" | tr ' ' '\n') <(echo "$GOT" | tr ' ' '\n') >&2 || true
  exit 1
fi
echo "args identical to pl122"

echo "=== ADT delta vs pl122 (only the GIC node / arm-io ranges may differ) ==="
python3 scratch/assert-adt-delta.py "$OUT/kernel.macho.adt" "$PL122/kernel.macho.adt"

echo "=== everything else byte-identical to pl122 ==="
for n in kernel.macho.vroot payload.img; do
  if [ "$n" = payload.img ]; then continue; fi
  cmp "$OUT/$n" "$PL122/$n" && echo "$n identical"
done
cmp "$OUT/kernel.macho.lzma" "$PL122/kernel.macho.lzma" 2>/dev/null && echo "kernel.macho.lzma identical" || \
  cmp "$ROOT/out/pl-prelink-46180577254/kernel/kernel.macho.lzma" "$PL122/kernel.macho.lzma" && echo "kernel.macho.lzma identical (shared cache)"
python3 - "$OUT/payload.img" "$PL122/payload.img" <<'EOF'
import sys, subprocess, hashlib
def files(img):
    out = {}
    def visit(d):
        for name in [l.strip() for l in subprocess.run(['mdir','-i',img,'-b',d],capture_output=True,text=True,check=True).stdout.splitlines() if l.strip()]:
            full = name if name.startswith('::/') else f'{d}/{name}'
            if full.endswith('/'): visit(full); continue
            out[full] = hashlib.sha256(subprocess.check_output(['mtype','-i',img,full])).hexdigest()[:16]
    visit('::/EFI'); return out
a, b = files(sys.argv[1]), files(sys.argv[2])
diff = [k for k in sorted(set(a)|set(b)) if a.get(k) != b.get(k)]
print('payload files differing from pl122:', diff)
sys.exit(0 if diff == ['::/EFI/UniXNU/Payloads/kernel.macho.adt'] else 1)
EOF
cat "${OUT%-unsigned}-signed/signing-report.json" | head -8
echo PL123_PACKAGE_PASS
