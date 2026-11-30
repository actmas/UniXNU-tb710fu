#!/usr/bin/env python3
"""Package pl16 + data.dbr + Apple TrustCache + CTRR/PackedRAMDisk ADT into expanded 56 MiB FAT32 vendor_boot and AVB-sign."""
import argparse
import hashlib
import lzma
import os
import pathlib
import struct
import subprocess
import sys
import tempfile
import tomllib
import zipfile

os.chdir('/mnt/d/unixnu-tb710fu-clean')
sys.path.insert(0, 'tools')
import package_source_storage as pss

TC_PATH = pathlib.Path('out/macos-27.3-26C5035r.trustcache')
TC_SHA = '002db2e6ee9000c891bad43247bfa9c55ad6d3b2ee62e6c0b9e1965e78926da6'
DATA_SEED_PATH = pathlib.Path('out/artifacts/tb710fu-data-seed-45265714238/tb710fu-data-seed-45265714238/data.dbr')
DATA_SEED_SHA = 'bb03d1de3343a59c3d392964500e235f584eb7cee763272277ffa49bf82db708'
SOURCE_VENDOR = pathlib.Path('out/live-checkpoints-44883138301-cdc-async-signed/vendor_boot.img')
SOURCE_VBMETA = pathlib.Path('out/live-checkpoints-44883138301-cdc-async-signed/vbmeta.img')
SOURCE_BOOT = pathlib.Path('out/live-checkpoints-44883138301-cdc-async-signed/boot.img')
PAYLOAD_BYTES = 56 * 1024 * 1024  # 58,720,256 B (page-aligned, fits comfortably under 96 MiB vendor_boot_b)


def align(x, page):
    return (x + page - 1) // page * page


def enc_prop(k, v):
    return k.encode().ljust(32, b'\0') + struct.pack('<I', len(v)) + v + b'\0' * ((-len(v)) & 3)


def enc_node(n):
    props, kids = n
    out = bytearray(struct.pack('<II', len(props), len(kids)))
    for k, v in props:
        out += enc_prop(k, v)
    for c in kids:
        out += enc_node(c)
    return bytes(out)


def mtype(img, path):
    return subprocess.check_output(['mtype', '-i', str(img), path])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--run', required=True, help='GitHub Actions kernel run ID')
    ap.add_argument('--kernel', required=True, type=pathlib.Path, help='Path to raw kernel.macho')
    ap.add_argument('--tag', default='data-reset', help='Output suffix tag')
    ap.add_argument('--no-data-reset', action='store_true', help='Omit data-reset=1 from default boot args')
    ap.add_argument('--trustcache', type=pathlib.Path, default=TC_PATH, help='Path to trustcache bundle')
    ap.add_argument('--gpu-addon', type=pathlib.Path, default=None, help='Optional NGPUADD2 addon (kernel.macho.gpuaddon)')
    ap.add_argument('--mem-size', default=None, help='Override /chosen/darwinboot-memory-size (e.g. 0x140000000) + excluded/outside tables')
    ap.add_argument('--live-checkpoints', action='store_true', help='Enable scrolling log + bottom status bar + single QR (no vc-text)')
    ap.add_argument('--no-live-log', action='store_true', help='Disable all live-log QR/checkpoints and vc-text (pure CDC COM5 logging)')
    ap.add_argument('--no-smp', action='store_true', help='Boot single-core (omit smp=1) to isolate SMP IPI/TLB issues')
    ap.add_argument('--single-entry', action='store_true', help='Only emit one macOS boot entry in unixnu.toml')
    ap.add_argument('--payload-mib', type=int, default=56, help='FAT32 payload size in MiB (default 56; use 78 for ADSP firmware addon)')
    ap.add_argument('--extra-args', default='', help='Extra kernel boot-args appended to base_args')
    ap.add_argument('--adt-vendor', type=pathlib.Path, default=None,
                    help='vendor_boot whose payload ADT is used as the base (default: SOURCE_VENDOR). '
                         'SOURCE_VENDOR (a07f2549, 11-18) predates the /arm-io/intc GIC node; every image '
                         'packaged from it since pl113 (11-29 08:55) lost CDC because ArmCpu::mapGic() '
                         'returns false without that node. Pass vendor_boot.img.orig-9cf7c32 to get the '
                         'ADT every CDC-working pl16..pl112 image was built from.')
    args = ap.parse_args()
    payload_bytes = args.payload_mib * 1024 * 1024

    raw = args.kernel.read_bytes()
    ksha = hashlib.sha256(raw).hexdigest()
    print(f'kernel: {args.kernel} bytes={len(raw)} sha256={ksha}')

    # 1. LZMA1 compress kernel with explicit uncompressed size header (reuse if already up to date)
    lzma_path = args.kernel.with_suffix('.macho.lzma')
    if lzma_path.is_file() and hashlib.sha256(lzma.decompress(lzma_path.read_bytes(), format=lzma.FORMAT_ALONE)).hexdigest() == ksha:
        fixed = lzma_path.read_bytes()
        print(f'lzma (reused): bytes={len(fixed)} sha256={hashlib.sha256(fixed).hexdigest()}')
    else:
        filters = [{'id': lzma.FILTER_LZMA1, 'preset': 6, 'dict_size': 8 * 1024 * 1024, 'lc': 3, 'lp': 0, 'pb': 2}]
        enc = lzma.compress(raw, format=lzma.FORMAT_ALONE, filters=filters)
        fixed = enc[:5] + len(raw).to_bytes(8, 'little') + enc[13:]
        lzma_path.write_bytes(fixed)
        assert hashlib.sha256(lzma.decompress(fixed, format=lzma.FORMAT_ALONE)).hexdigest() == ksha
        print(f'lzma: bytes={len(fixed)} sha256={hashlib.sha256(fixed).hexdigest()}')

    # Verify TrustCache and Data seed
    tc_bytes = args.trustcache.read_bytes()
    tc_sha = hashlib.sha256(tc_bytes).hexdigest()
    print(f'trustcache: {args.trustcache} bytes={len(tc_bytes)} sha256={tc_sha}')
    addon_bytes = args.gpu_addon.read_bytes() if args.gpu_addon else None
    addon_sha = hashlib.sha256(addon_bytes).hexdigest() if addon_bytes else None
    if addon_bytes:
        assert addon_bytes[:8] == b'NGPUADD2'
        print(f'gpu-addon: {args.gpu_addon} bytes={len(addon_bytes)} sha256={addon_sha}')
    seed_bytes = DATA_SEED_PATH.read_bytes()
    assert hashlib.sha256(seed_bytes).hexdigest() == DATA_SEED_SHA
    print(f'data.dbr: bytes={len(seed_bytes)} sha256={DATA_SEED_SHA}')

    U = pathlib.Path(f'out/pl16-{args.run}-{args.tag}-unsigned')
    S = pathlib.Path(f'out/pl16-{args.run}-{args.tag}-signed')
    for d in (U, S):
        subprocess.run(['rm', '-rf', str(d)], check=True)
    U.mkdir(parents=True, exist_ok=True)

    # 2. Parse source VNDRBOOT v4 sections
    svb = SOURCE_VENDOR.read_bytes()
    magic, ver, page, _, _, old_rsize = struct.unpack_from('<8s5I', svb, 0)
    assert magic == b'VNDRBOOT' and ver == 4 and page == 4096
    _, _, hdr_size, dtb_size, _ = struct.unpack_from('<I16sIIQ', svb, 2076)
    rtab_size, rtab_num, _, bc_size = struct.unpack_from('<4I', svb, 2112)
    assert rtab_num == 1
    off_ramdisk = align(hdr_size, page)
    off_dtb = off_ramdisk + align(old_rsize, page)
    off_rtab = off_dtb + align(dtb_size, page)
    off_bc = off_rtab + align(rtab_size, page)

    old_payload = U / 'orig_payload.img'
    old_payload.write_bytes(svb[off_ramdisk:off_ramdisk + old_rsize])

    # Extract baseline ADT and vroot (optionally from a different signed vendor_boot)
    if args.adt_vendor:
        avb = args.adt_vendor.read_bytes()
        assert avb[:8] == b'VNDRBOOT' and struct.unpack_from('<I', avb, 8)[0] == 4
        _, _, _, _, _, a_rsize = struct.unpack_from('<8s5I', avb, 0)
        _, _, a_hdr, _, _ = struct.unpack_from('<I16sIIQ', avb, 2076)
        a_off = align(a_hdr, 4096)
        adt_payload = U / 'adt_source_payload.img'
        adt_payload.write_bytes(avb[a_off:a_off + a_rsize])
        adt_src = adt_payload
        print(f'adt/vroot base: {args.adt_vendor} sha256={hashlib.sha256(avb).hexdigest()[:16]}')
    else:
        adt_src = old_payload
    orig_adt = mtype(adt_src, '::/EFI/UniXNU/Payloads/kernel.macho.adt')
    orig_vroot = mtype(adt_src, '::/EFI/UniXNU/Payloads/kernel.macho.vroot')
    assert len(orig_vroot) == 1712
    print(f'base ADT: {len(orig_adt)} B sha256={hashlib.sha256(orig_adt).hexdigest()[:16]} '
          f'intc={b"arm,gic-v3" in orig_adt}')

    # 3. Patch ADT: CTRR + TrustCache + PackedRAMDisk (no ephemeral-storage for persistent_data=true)
    tree = pss.read_nodes(orig_adt)
    assert enc_node(tree) == orig_adt
    chosen = pss.unique_child(tree, 'chosen')
    product = pss.unique_child(tree, 'product')
    product[0][:] = [
        (k, b'sRGB\x00' if k in ('artwork-display-gamut', 'ideal-screen-colorspace') else v)
        for k, v in product[0]
    ]
    if args.mem_size:
        msz = int(args.mem_size, 0)
        chosen[0][:] = [(k, struct.pack('<Q', msz) if k == 'darwinboot-memory-size' else v) for k, v in chosen[0]]
        if all(k != 'darwinboot-memory-excluded' for k, _ in chosen[0]):
            chosen[0].append(('darwinboot-memory-excluded', bytes(16 * 64)))
        if all(k != 'darwinboot-memory-outside' for k, _ in chosen[0]):
            chosen[0].append(('darwinboot-memory-outside', bytes(16 * 64)))
    chosen[0].append(('kernel-ctrr-to-be-enabled', struct.pack('<I', 1)))
    mmap = pss.unique_child(chosen, 'memory-map')
    assert all(k not in ('TrustCache', 'PackedRAMDisk', 'RAMDisk', 'GpuAddon') for k, _ in mmap[0])
    mmap[0].append(('TrustCache', bytes(16)))
    mmap[0].append(('PackedRAMDisk', bytes(16)))
    if args.gpu_addon:
        mmap[0].append(('GpuAddon', bytes(16)))
    adt = enc_node(tree)
    adt_path = U / 'kernel.macho.adt'
    adt_path.write_bytes(adt)
    subprocess.check_call([sys.executable, 'tools/check_adt_identity.py', '--adt', str(adt_path)])
    vroot_path = U / 'kernel.macho.vroot'
    vroot_path.write_bytes(orig_vroot)

    # 4. Build unixnu.toml with initrd = "Payloads/scratch-data.img"
    if args.no_live_log:
        base_args = (
            '-v serial=3 debug=0x14e kt_fixed_zones=120 -no_slto_panic use_contiguous_hint=0 '
            'native-source-storage=1 native-ufs-root=1 tb710fu-cdc=1 '
            'kc-segment-release=0 tb710fu-root-partition=unixnu smp=1 '
            'armcpu-spi-ipi=1 armcpu-self-ipi=1 exec-log=1 '
            'sheng-data-persist=2 data-persist=2 apfs-boot-shim=1 '
            'disable-watchdogd=1 aks=1 aks-sls=3 no-lc=1 timebase-hz=24000000 kern.maxvnodes=65536 ml-timeout-sched-preemption=0 sched_preemption_disable_debug_mode=0 tb710fu-gop=1 offline-legacy-gop=1 offline-legacy-validate=1 offline-legacy-transfer=1 offline-legacy-pm=1 offline-legacy-phase=4 offline-legacy-register=1 offline-legacy-cpu-present=1 vsync=120 vsync-fixed=1'
        )
    elif args.live_checkpoints:
        base_args = (
            '-v serial=3 debug=0x14e kt_fixed_zones=120 -no_slto_panic use_contiguous_hint=0 '
            'native-source-storage=1 native-ufs-root=1 tb710fu-cdc=1 '
            'tb710fu-live-log=1 tb710fu-live-checkpoints=1 '
            'kc-segment-release=0 tb710fu-root-partition=unixnu smp=1 '
            'armcpu-spi-ipi=1 armcpu-self-ipi=1 exec-log=1 '
            'sheng-data-persist=2 data-persist=2 apfs-boot-shim=1 '
            'disable-watchdogd=1 aks=1 aks-sls=3'
        )
    else:
        base_args = (
            '-v serial=3 debug=0x14e kt_fixed_zones=120 -no_slto_panic use_contiguous_hint=0 vc-text=1 '
            'native-source-storage=1 native-ufs-root=1 tb710fu-cdc=1 '
            'kc-segment-release=0 tb710fu-root-partition=unixnu smp=1 '
            'armcpu-spi-ipi=1 armcpu-self-ipi=1 exec-log=1 tb710fu-live-log=1 '
            'sheng-data-persist=2 data-persist=2 apfs-boot-shim=1 '
            'disable-watchdogd=1 aks=1 aks-sls=3'
        )
    # tb710fu-gop=1 hands the 3200x2000 panel to WindowServer through the GOP
    # display provider (IOMobileFramebufferLegacy). vc-text=1 would install the
    # polling text console on that same framebuffer and repaint over the
    # WindowServer/loginwindow output, so it may only be present when the GOP
    # path is off. Enforce that here instead of trusting every branch above.
    if 'tb710fu-gop=1' in base_args:
        base_args = base_args.replace('vc-text=1 ', '')
        base_args = base_args.replace('vc-text=1', '')
    if args.no_smp:
        base_args = base_args.replace(' smp=1 ', ' ')
    if args.extra_args.strip():
        base_args = base_args + ' ' + args.extra_args.strip()
    default_args = base_args if args.no_data_reset else (base_args + ' data-reset=1')
    second_entry = '' if args.single_entry else (
        '[[entry]]\n'
        'id = "persist"\n'
        'title = "UniXNU macOS 27 (keep Data)"\n'
        'type = "xnu"\n'
        'path = "Payloads/kernel.macho"\n'
        'initrd = "Payloads/scratch-data.img"\n'
        f'args = "{base_args}"\n'
    )
    toml_text = (
        'version = 1\n'
        '[boot]\n'
        'timeout = 3\n'
        'default = "xnu"\n'
        '[kits]\n'
        'autoload = false\n'
        '[[entry]]\n'
        'id = "xnu"\n'
        'title = "UniXNU macOS 27"\n'
        'type = "xnu"\n'
        'path = "Payloads/kernel.macho"\n'
        'initrd = "Payloads/scratch-data.img"\n'
        f'args = "{default_args}"\n'
        f'{second_entry}'
        '[[entry]]\n'
        'id = "reset"\n'
        'title = "Restart"\n'
        'type = "action"\n'
        'action = "reset"\n'
        '[[entry]]\n'
        'id = "shutdown"\n'
        'title = "Power off"\n'
        'type = "action"\n'
        'action = "shutdown"\n'
    )
    parsed = tomllib.loads(toml_text)
    assert parsed['entry'][0]['initrd'] == 'Payloads/scratch-data.img'
    toml_path = U / 'unixnu.toml'
    toml_path.write_text(toml_text)

    # 5. Create expanded FAT32 payload.img
    payload = U / 'payload.img'
    with payload.open('wb') as f:
        f.truncate(payload_bytes)
    subprocess.check_call(['mformat', '-i', str(payload), '-F', '-v', 'UNIXNULZ', '-N', '53484E47', '::'])
    subprocess.check_call(['mmd', '-i', str(payload), '::/EFI'])
    subprocess.check_call(['mmd', '-i', str(payload), '::/EFI/UniXNU'])
    subprocess.check_call(['mmd', '-i', str(payload), '::/EFI/UniXNU/Payloads'])
    copy_list = [
        (toml_path, '::/EFI/UniXNU/unixnu.toml'),
        (lzma_path, '::/EFI/UniXNU/Payloads/kernel.macho'),
        (adt_path, '::/EFI/UniXNU/Payloads/kernel.macho.adt'),
        (vroot_path, '::/EFI/UniXNU/Payloads/kernel.macho.vroot'),
        (args.trustcache, '::/EFI/UniXNU/Payloads/kernel.macho.trustcache'),
        (DATA_SEED_PATH, '::/EFI/UniXNU/Payloads/scratch-data.img'),
    ]
    if args.gpu_addon:
        copy_list.append((args.gpu_addon, '::/EFI/UniXNU/Payloads/kernel.macho.gpuaddon'))
    for src, dst in copy_list:
        subprocess.check_call(['mcopy', '-o', '-i', str(payload), str(src), dst])

    pl_bytes = payload.read_bytes()
    assert len(pl_bytes) == payload_bytes

    # 6. Rebuild VNDRBOOT v4 unsigned image with updated ramdisk size + ramdisk table entry
    hdr = bytearray(svb[:off_ramdisk])
    struct.pack_into('<I', hdr, 24, payload_bytes)
    dtb_block = svb[off_dtb:off_dtb + align(dtb_size, page)]
    rtab_block = bytearray(svb[off_rtab:off_rtab + align(rtab_size, page)])
    struct.pack_into('<I', rtab_block, 0, payload_bytes)
    bc_block = svb[off_bc:off_bc + align(bc_size, page)]
    unsigned_bytes = bytes(hdr) + pl_bytes + dtb_block + bytes(rtab_block) + bc_block
    assert len(unsigned_bytes) < len(svb) - 65536, 'Exceeded vendor_boot partition size!'
    unsigned = U / 'vendor_boot.unsigned.img'
    unsigned.write_bytes(unsigned_bytes)
    usha = hashlib.sha256(unsigned_bytes).hexdigest()
    print(f'vendor_boot.unsigned.img: bytes={len(unsigned_bytes)} sha256={usha}')

    # 7. AVB-sign vendor_boot.img + vbmeta.img
    subprocess.check_call([
        sys.executable, 'tools/sign_kernel_probe_pair.py',
        '--avbtool', '/mnt/d/avbtool/tools/avbtool.py',
        '--key', '/mnt/d/avbtool/tools/pem/testkey_rsa4096.pem',
        '--unsigned-vendor', str(unsigned),
        '--unsigned-sha256', usha,
        '--source-vendor', str(SOURCE_VENDOR),
        '--source-vbmeta', str(SOURCE_VBMETA),
        '--output-dir', str(S),
    ])
    subprocess.check_call(['cp', str(SOURCE_BOOT), str(S / 'boot.img')])

    # 8. Signed FAT readback verification
    signed_vb = (S / 'vendor_boot.img').read_bytes()
    spage, slen = struct.unpack_from('<I', signed_vb, 12)[0], struct.unpack_from('<I', signed_vb, 24)[0]
    assert spage == 4096 and slen == payload_bytes
    with tempfile.NamedTemporaryFile(suffix='.img') as tf:
        tf.write(signed_vb[spage:spage + slen])
        tf.flush()
        rt = mtype(tf.name, '::/EFI/UniXNU/unixnu.toml').decode()
        ra = mtype(tf.name, '::/EFI/UniXNU/Payloads/kernel.macho.adt')
        rc = mtype(tf.name, '::/EFI/UniXNU/Payloads/kernel.macho.trustcache')
        rd = mtype(tf.name, '::/EFI/UniXNU/Payloads/scratch-data.img')
        rk = mtype(tf.name, '::/EFI/UniXNU/Payloads/kernel.macho')
        assert 'initrd = "Payloads/scratch-data.img"' in rt
        assert 'data-persist=2' in rt and 'apfs-boot-shim=1' in rt
        assert b'kernel-ctrr-to-be-enabled' in ra and b'TrustCache' in ra and b'PackedRAMDisk' in ra
        # Without /arm-io/intc the kernel never maps the GIC (ArmCpu::mapGic -> false),
        # no interrupt fires and CDC never enumerates (pl113..pl122, 2026-11-29/30).
        assert b'arm,gic-v3' in ra and b'intc' in ra and b'redistributor-stride' in ra, \
            'kernel ADT lost the GIC node; the image would boot without interrupts/CDC'
        assert hashlib.sha256(rc).hexdigest() == tc_sha
        if args.gpu_addon:
            rg = mtype(tf.name, '::/EFI/UniXNU/Payloads/kernel.macho.gpuaddon')
            assert b'GpuAddon' in ra and hashlib.sha256(rg).hexdigest() == addon_sha
        assert hashlib.sha256(rd).hexdigest() == DATA_SEED_SHA
        assert hashlib.sha256(lzma.decompress(rk, format=lzma.FORMAT_ALONE)).hexdigest() == ksha
    print('signed FAT readback PASS')
    for n in ('vendor_boot.img', 'vbmeta.img'):
        b = (S / n).read_bytes()
        print(n, len(b), hashlib.sha256(b).hexdigest())
    z = pathlib.Path(f'out/tb710fu-pl16-{args.run}-{args.tag}-signed.zip')
    with zipfile.ZipFile(z, 'w', zipfile.ZIP_DEFLATED) as zf:
        for n in ('boot.img', 'vendor_boot.img', 'vbmeta.img'):
            zf.write(S / n, arcname=n)
    print('ZIP', z, z.stat().st_size, hashlib.sha256(z.read_bytes()).hexdigest())
    print('PL16_DATA_PACKAGE_PASS')


if __name__ == '__main__':
    main()
