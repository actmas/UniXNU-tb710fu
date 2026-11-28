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
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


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

    if not args.force:
        have = head_commit()
        if have == commit:
            print(f'mesa-work already at {commit[:12]}')
            return 0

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

    # The pin lists directories only. `meson setup` also needs the top-level build
    # files, which a directories-only sparse checkout would omit, so add the root
    # files the build reads. This Mesa revision names the option file
    # meson.options (not meson_options.txt); absent paths in the list are ignored.
    root_files = ['meson.build', 'meson.options', 'VERSION']
    lines = ['/' + d for d in sparse] + ['/' + f for f in root_files]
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

    have = head_commit()
    if have != commit:
        raise SystemExit(f'mesa-work HEAD is {have}, expected {commit}')

    missing = [d for d in sparse if not (target / d).exists()]
    if missing:
        print(f'note: {len(missing)} sparse directories absent from the pin tree: '
              + ', '.join(missing[:5]) + ('...' if len(missing) > 5 else ''))

    print(f'mesa-work ready at {commit}')
    print(f'  sparse directories: {len(sparse)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
