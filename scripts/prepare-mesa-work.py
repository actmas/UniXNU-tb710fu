"""Materialise UniXNU's pinned Mesa sparse checkout at .cache/mesa-work.

UniXNU's GPU/Metal builders read Mesa sources from `.cache/mesa-work` and never
create it: build-turnip-darwin.py does

    SOURCE = ROOT / '.cache/mesa-work'
    if read(['git', '-C', SOURCE, 'rev-parse', 'HEAD']) != pins['mesa']['commit']:
        sys.exit('Pinned Mesa source differs')

so on a fresh runner that directory is absent, `git rev-parse` returns 128, and
the addon build dies before it ever reaches the plugin. The migration guide lists
`.cache/mesa-work` as a prerequisite input, so preparing it is the caller's job.

This script does exactly that, using the pins UniXNU already records in
scripts/data/adreno-compiler-inputs.json (repository, mirror, commit,
sparse_directories) so the tree matches what the builders verify.

Kept in our repo rather than patched into UniXNU: the checkout is an input, not a
source change, and the pinned UniXNU commit must stay untouched apart from
patches/adreno-metal.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(cmd, **kw):
    # check defaults to True so a failed command stops the preparation; callers
    # that want to tolerate a non-zero exit pass check=False explicitly.
    kw.setdefault('check', True)
    return subprocess.run([str(c) for c in cmd], **kw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--framework', type=Path, default=ROOT / '.work/UniXNU',
                        help='checked-out UniXNU framework')
    parser.add_argument('--force', action='store_true',
                        help='re-clone even when the tree is already at the pin')
    args = parser.parse_args()

    pins_path = args.framework / 'scripts/data/adreno-compiler-inputs.json'
    if not pins_path.is_file():
        raise SystemExit(f'{pins_path}: UniXNU pins not found; check out the framework first')
    pins = json.loads(pins_path.read_text())
    if 'mesa' not in pins:
        raise SystemExit(f'{pins_path}: no mesa pin entry')
    mesa = pins['mesa']
    commit = mesa['commit']
    repo = mesa['repository']
    mirror = mesa.get('mirror')
    sparse = mesa.get('sparse_directories') or []

    target = args.framework / '.cache/mesa-work'

    def head_commit():
        try:
            out = subprocess.run(['git', '-C', str(target), 'rev-parse', 'HEAD'],
                                 capture_output=True, text=True)
        except OSError:
            return None
        if out.returncode != 0:
            return None
        return out.stdout.strip()

    # A correct HEAD does not mean the tree is usable: the builders also need the
    # recorded patch series applied, and the toolchain, translator and submodules
    # prepared. An earlier version duplicated the tail here and silently skipped
    # prepare_submodules(); instead the checkout step is skipped when the tree is
    # already right, and the shared tail always runs.
    tree_ok = False
    if not args.force and head_commit() == commit:
        print(f'mesa-work already at {commit[:12]}')
        tree_ok = True

    if not tree_ok:
        do_checkout(target, repo, mirror, commit, sparse)

    have = head_commit()
    if have != commit:
        raise SystemExit(f'mesa-work HEAD is {have}, expected {commit}')

    missing = [d for d in sparse if not (target / d).exists()]
    if missing:
        print(f'note: {len(missing)} sparse directories absent from the pin tree: '
              + ', '.join(missing[:5]) + ('...' if len(missing) > 5 else ''))

    print(f'mesa-work ready at {commit}')

    # Shared tail: always runs, so no preparation step can be skipped by an early
    # return the way prepare_submodules() once was.
    apply_recorded_patches(args.framework, target, pins)
    prepare_toolchain(args.framework)
    prepare_gpu_references(args.framework)
    prepare_submodules(args.framework)
    return 0


def do_checkout(target, repo, mirror, commit, sparse):
    """Clone the pinned Mesa tree with the sparse worktree the builders expect."""
    # Start from a clean tree so a partial or wrong-SHA checkout cannot survive.
    if target.exists():
        print(f'removing {target}')
        for child in target.rglob('*'):
            try:
                child.chmod(0o700)
            except OSError:
                pass
        shutil.rmtree(target, ignore_errors=True)
        if target.exists():
            # Git's object files on Windows are read-only; a second pass with the
            # attribute cleared is usually enough.
            run(['cmd', '/c', 'attrib', '-R', str(target), '/S', '/D'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            shutil.rmtree(target, ignore_errors=True)
        if target.exists():
            raise SystemExit(f'{target} could not be removed; close anything using it')

    target.mkdir(parents=True, exist_ok=True)
    print(f'init {target}')
    run(['git', '-C', target, 'init', '--quiet'])
    run(['git', '-C', target, 'remote', 'add', 'origin', repo])
    if mirror:
        run(['git', '-C', target, 'remote', 'add', 'mirror', mirror])

    # Partial clone keeps the fetch small; sparse-checkout narrows the worktree to
    # the directories the builders include. Both are recorded in the pin.
    run(['git', '-C', target, 'config', 'core.sparseCheckout', 'true'])
    run(['git', '-C', target, 'config', 'extensions.partialClone', 'origin'])

    info = target / '.git/info'
    info.mkdir(parents=True, exist_ok=True)

    # The pin lists directories only. `meson setup` also needs the meson.build file
    # at every level it descends into, and a directories-only sparse checkout omits
    # those files. One round of failures came from exactly this:
    #   meson.build:2526  subdir('src')  -> 'src/meson.build' missing
    # so the build files are added explicitly next to the pinned directories.
    # This Mesa revision names the option file meson.options, not meson_options.txt.
    build_files = [
        'meson.build', 'meson.options', 'VERSION',
        'include/meson.build',
        'bin/meson.build',
        'src/meson.build',
    ]
    # Every intermediate meson.build on the way to a pinned subdirectory must be
    # present too, e.g. src/gallium/meson.build and
    # src/gallium/auxiliary/meson.build for src/gallium/auxiliary/util .
    seen = set()
    for d in sparse:
        parts = d.split('/')
        for i in range(1, len(parts)):
            parent = '/'.join(parts[:i])
            if parent in seen:
                continue
            seen.add(parent)
            build_files.append(parent + '/meson.build')

    lines = ['/' + d for d in sparse] + ['/' + f for f in dict.fromkeys(build_files)]
    (info / 'sparse-checkout').write_text('\n'.join(lines) + '\n')

    def fetch_from(remote):
        run(['git', '-C', target, 'fetch', '--quiet', '--filter=blob:none',
             '--depth=1', remote, commit], stdout=subprocess.DEVNULL)

    print(f'fetch {commit[:12]} from {repo}')
    try:
        fetch_from('origin')
    except subprocess.CalledProcessError:
        if not mirror:
            raise
        print(f'origin failed; trying mirror {mirror}')
        fetch_from('mirror')

    run(['git', '-C', target, 'checkout', '--quiet', '--detach', commit])
    # The worktree materialises from .git/info/sparse-checkout at checkout time;
    # run it once more so the root build files added above are actually written.
    run(['git', '-C', target, 'read-tree', '-mu', 'HEAD'])
    run(['git', '-C', target, 'reset', '--quiet', '--hard', commit])
    print(f'  sparse directories: {len(sparse)}')


def prepare_submodules(framework):
    """Initialise the UniXNU submodules the plugin build compiles against.

    The framework clone is --filter=blob:none, so every submodule arrives as an
    empty directory. build-tb710fu-gpu-addon.py only initialises
    drivers/AdrenoMetal; the plugin build also compiles kits/AdrenoPM4 directly:

        xcrun clang -std=c11 -c ROOT/kits/AdrenoPM4/AdrenoPM4.c -o pm4
        clang: error: no such file or directory: '.../kits/AdrenoPM4/AdrenoPM4.c'

    so the kits are initialised here. Anything already populated is left alone.
    """
    gitmodules = framework / '.gitmodules'
    if not gitmodules.is_file():
        print('no .gitmodules in the framework; skipping submodules')
        return

    wanted = ['kits/AdrenoPM4', 'kits/AdrenoFirmware', 'drivers/GopFramebuffer']
    import re
    text = gitmodules.read_text()
    declared = set(re.findall(r'^\s*path\s*=\s*(\S+)', text, re.M))

    # drivers/AdrenoMetal is the plugin itself; anything it reaches with a relative
    # #include "../X/..." is another submodule that must be present. Scanning the
    # headers is what catches drivers/GopFramebuffer:
    #   GpuScanoutPresenter.h:16  #include "../GopFramebuffer/NativeGOPWire.h"
    adreno_metal = framework / 'drivers/AdrenoMetal'
    if adreno_metal.is_dir():
        for header in adreno_metal.rglob('*'):
            if header.suffix not in ('.h', '.hpp', '.mm', '.cpp', '.c'):
                continue
            try:
                body = header.read_text(errors='replace')
            except OSError:
                continue
            for rel in re.findall(r'#\s*include\s+"\.\./([A-Za-z0-9_]+)/', body):
                candidate = f'drivers/{rel}'
                if candidate in declared and candidate not in wanted:
                    wanted.append(candidate)

    targets = [p for p in dict.fromkeys(wanted) if p in declared]
    if not targets:
        print('no relevant submodule paths declared; skipping')
        return

    for rel in targets:
        path = framework / rel
        populated = path.is_dir() and any(path.iterdir()) if path.exists() else False
        if populated:
            print(f'submodule {rel} already populated')
            continue
        print(f'initialising submodule {rel}')
        result = subprocess.run(
            ['git', '-C', str(framework), 'submodule', 'update', '--init', '--depth=1', rel],
            capture_output=True, text=True)
        if result.returncode:
            raise SystemExit(f'submodule {rel} did not initialise:\n{result.stderr}')
        if not (path.is_dir() and any(path.iterdir())):
            raise SystemExit(f'submodule {rel} is still empty after update')
    print(f'submodules ready: {", ".join(targets)}')


def prepare_gpu_references(framework):
    """Check out the metal2vulkan translator the bridge build reads.

    build-adreno-metal-bridge.py builds drivers/AdrenoMetal/bridge/NativeMetalBridge.rs
    against the pinned translator and runs

        git -C .cache/gpu-reference/metal2vulkan rev-parse HEAD

    which fails on a fresh runner the same way the Mesa tree did. The pin lives in
    scripts/data/gpu-metal-vulkan-inputs.json under 'translator', and UniXNU's own
    build-boot-runtime.py checks it out with a depth-1 fetch, so the same shape is
    used here.
    """
    pins_path = framework / 'scripts/data/gpu-metal-vulkan-inputs.json'
    if not pins_path.is_file():
        print(f'{pins_path} absent; skipping the gpu-reference checkouts')
        return
    data = json.loads(pins_path.read_text())
    translator = data.get('translator')
    if not translator:
        print('no translator pin; skipping .cache/gpu-reference/metal2vulkan')
        return

    path = framework / '.cache/gpu-reference/metal2vulkan'
    commit = translator['commit']
    repo = translator.get('mirror') or translator['repository']

    def head():
        try:
            out = subprocess.run(['git', '-C', str(path), 'rev-parse', 'HEAD'],
                                 capture_output=True, text=True)
        except OSError:
            return None
        return out.stdout.strip() if out.returncode == 0 else None

    if head() == commit:
        print(f'metal2vulkan already at {commit[:12]}')
        return

    if path.exists():
        print(f'removing mismatched {path}')
        for child in path.rglob('*'):
            try:
                child.chmod(0o700)
            except OSError:
                pass
        shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)

    print(f'fetch metal2vulkan {commit[:12]} from {repo}')
    run(['git', '-C', path, 'init', '--quiet'])
    if translator.get('mirror'):
        run(['git', '-C', path, 'remote', 'add', 'origin', translator['mirror']])
    run(['git', '-C', path, 'fetch', '--quiet', '--depth=1',
         '--filter=blob:none', repo, commit])
    run(['git', '-C', path, 'checkout', '--quiet', '--detach', 'FETCH_HEAD'])

    if head() != commit:
        raise SystemExit(f'{path} HEAD is {head()}, expected {commit}')

    # The pin also records a digest per file; check the ones the bridge reads.
    # Compare against both the raw bytes and the LF-normalised form: git converts
    # line endings on checkout when core.autocrlf is set (Windows), while the pin is
    # recorded over the repository content. CI is macOS and hits the raw path.
    import hashlib
    for rel, want in (translator.get('files') or {}).items():
        target_file = path / rel
        if not target_file.is_file():
            raise SystemExit(f'{path}: pinned file missing: {rel}')
        raw = target_file.read_bytes()
        candidates = {
            hashlib.sha256(raw).hexdigest(),
            hashlib.sha256(raw.replace(b'\r\n', b'\n')).hexdigest(),
        }
        if want not in candidates:
            raise SystemExit(f'{path}: {rel} digest {sorted(candidates)} '
                             f'!= pinned {want}')
    print(f'  metal2vulkan ready at {commit[:12]}, '
          f'{len(translator.get("files") or {})} pinned files verified')


def apply_recorded_patches(framework, target, pins):
    """Apply the recorded Mesa patch series on top of the pinned commit.

    build-turnip-darwin.py runs validate_recorded_patches(), which copies the
    files the series touches into a scratch tree and reverse-applies the series to
    prove it reconstructs the pinned source. Four files the series needs do not
    exist in the commit at all -- they are created by the patches:

        src/freedreno/vulkan/tu_knl_darwin.cc
        src/freedreno/vulkan/tu_builtin_cache.cc
        src/freedreno/vulkan/tu_builtin_cache.h
        src/freedreno/vulkan/tu_frame_diagnostic.h

    So the tree the builders expect is not the bare pin, it is the pin with the
    whole series applied. Without this the validator fails with
    'Recorded Mesa patch sequence differs' / 'tu_knl_darwin.cc: No such file'.
    """
    recorded = pins.get('patches') or []
    if not recorded:
        print('no recorded Mesa patch series; tree left at the pin')
        return

    # Is the series already in the tree? Checking patches individually is wrong here:
    # the series overlaps, so an early patch's reverse check fails once a later patch
    # has rewritten the same lines, and re-applying duplicates it. Test the series as
    # a whole by reverse-applying it in reverse order; that only succeeds on the
    # fully applied tree.
    def series_applied():
        scratch = framework / '.cache/.patch-probe'
        if scratch.exists():
            shutil.rmtree(scratch, ignore_errors=True)
        scratch.mkdir(parents=True, exist_ok=True)
        try:
            # Copy the files the series touches, then reverse-apply the whole series.
            touched = set()
            import re
            for name in recorded:
                text = (framework / name).read_text()
                touched.update(re.findall(r'^diff --git a/(\S+) b/\1$', text, re.M))
            for rel in touched:
                src = target / rel
                if src.is_file():
                    dst = scratch / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(src.read_bytes())
            subprocess.run(['git', '-C', str(scratch), 'init', '--quiet'],
                           check=True, capture_output=True)
            for name in reversed(recorded):
                r = subprocess.run(
                    ['git', '-C', str(scratch), 'apply', '--reverse',
                     str((framework / name).resolve())],
                    capture_output=True, text=True)
                if r.returncode != 0:
                    return False
            return True
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    if series_applied():
        print(f'mesa patch series already applied ({len(recorded)} patches)')
        return

    print(f'applying {len(recorded)} recorded Mesa patches in order')
    for name in recorded:
        patch_path = framework / name
        if not patch_path.is_file():
            raise SystemExit(f'{patch_path}: recorded patch missing')
        result = subprocess.run(['git', '-C', str(target), 'apply',
                                 str(patch_path.resolve())],
                                capture_output=True, text=True)
        if result.returncode:
            raise SystemExit(f'{name} did not apply (the tree must be the bare pin '
                             f'before the series):\n{result.stderr}')
    print('mesa patch series applied')


def prepare_toolchain(framework):
    """Create the venv and tools directories the Turnip build reads.

    build-turnip-darwin.py prepends both to PATH and then calls
    `.cache/mesa-venv/bin/meson` by absolute path, so they must exist before the
    build starts:

    * mesa-tools/bin needs GNU Bison 3 or newer: Mesa's ir3 parser passes
      -Wcounterexamples, which Xcode's Bison 2.3 rejects.
    * mesa-venv is a Python venv holding meson and ninja.

    Nothing here is cached in the repo; it is toolchain, like the Mesa tree.
    """
    cache = framework / '.cache'
    cache.mkdir(parents=True, exist_ok=True)

    if sys.platform != 'darwin':
        # The venv layout the builders call (bin/pip, bin/meson) is Unix-only and so
        # is the Bison 3 check. CI is macOS; skipping here keeps the rest of the
        # preparation testable on a Windows host.
        print(f'toolchain step skipped on {sys.platform} '
              '(the builders only run on macOS)')
        return

    venv = cache / 'mesa-venv'
    meson_bin = venv / 'bin/meson'
    # Mesa's meson.build checks three Python modules before it will configure:
    #   :1101 mako >= 0.8.0   ('import mako')
    #   :1126 PyYAML          ('import yaml')
    #   :1140 packaging       (or distutils, which python@3.15 removed)
    # Missing any of them stops setup with 'Problem encountered' and no other
    # clue, so install all three and verify them here instead.
    mesa_python_requirements = ['meson', 'ninja', 'mako', 'packaging', 'pyyaml']
    mesa_python_modules = ['mako', 'yaml', 'packaging']
    if not meson_bin.exists():
        print(f'creating {venv}')
        run([sys.executable, '-m', 'venv', str(venv)])
        run([str(venv / 'bin/pip'), 'install', '--quiet', '--upgrade', 'pip'])
        run([str(venv / 'bin/pip'), 'install', '--quiet', *mesa_python_requirements])
    else:
        print(f'meson already at {meson_bin}')
        run([str(venv / 'bin/pip'), 'install', '--quiet', *mesa_python_requirements])
    if not meson_bin.exists():
        raise SystemExit(f'{meson_bin} still missing after installing meson')

    # Confirm the venv really satisfies Mesa's configure-time checks, so a missing
    # module fails here with a clear message instead of inside meson's output.
    probe = subprocess.run(
        [str(venv / 'bin/python'), '-c',
         'import importlib.util, sys\n'
         'mods = ["mako", "yaml", "packaging"]\n'
         'missing = [m for m in mods if importlib.util.find_spec(m) is None]\n'
         'print("ok" if not missing else "missing: " + ",".join(missing))\n'
         'sys.exit(0 if not missing else 1)'],
        capture_output=True, text=True)
    if probe.returncode != 0:
        raise SystemExit('mesa-venv is missing modules Mesa requires: '
                         + probe.stdout.strip() + '\n' + probe.stderr.strip())
    print(f'  venv modules {", ".join(mesa_python_modules)} present')

    # Bison 3+ is taken from here before Xcode's. Prefer a system bison that is
    # new enough; only build one when the runner does not have it.
    tools_bin = cache / 'mesa-tools/bin'
    tools_bin.mkdir(parents=True, exist_ok=True)
    local_bison = tools_bin / 'bison'

    def bison_ok(path):
        out = subprocess.run([str(path), '--version'], capture_output=True, text=True)
        if out.returncode != 0:
            return False
        text = out.stdout.splitlines()[0] if out.stdout else ''
        digits = [int(p) for p in ''.join(c if c.isdigit() else ' ' for c in text).split()][:1]
        return bool(digits) and digits[0] >= 3

    if local_bison.exists() and bison_ok(local_bison):
        print(f'bison 3 already at {local_bison}')
    else:
        system = shutil.which('bison')
        if system and bison_ok(system):
            print(f'using system bison at {system}')
            symlink_or_copy(system, local_bison)
        else:
            # Xcode ships Bison 2.3, so a brew install is the portable route.
            print('installing bison 3')
            run(['brew', 'install', 'bison'], check=False)
            found = shutil.which('bison')
            candidates = [found] if found else []
            for prefix in ('/opt/homebrew/opt/bison/bin/bison', '/usr/local/opt/bison/bin/bison'):
                candidates.append(prefix)
            for cand in candidates:
                if cand and Path(cand).exists() and bison_ok(cand):
                    symlink_or_copy(cand, local_bison)
                    break
            else:
                raise SystemExit('no Bison 3 on this runner (Mesa ir3 needs >= 3)')

    if not bison_ok(local_bison):
        raise SystemExit(f'{local_bison} is not Bison 3 or newer')
    print(f'toolchain ready: {tools_bin}, {venv}')


def symlink_or_copy(src, dst):
    if dst.exists() or dst.is_symlink():
        dst.unlink()
    try:
        dst.symlink_to(src)
    except OSError:
        shutil.copy2(src, dst)


if __name__ == '__main__':
    sys.exit(main())
