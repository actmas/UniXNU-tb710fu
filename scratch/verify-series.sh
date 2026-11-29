#!/usr/bin/env bash
# Verify the reduced series applies cleanly to a pristine XNU tree.
#
# Dropping 0054 and 0055 from patches/xnu/series is only safe if the remaining 53
# patches still apply in order, because 0054 rewrote hunk context that 0053
# produced. A local apply run answers that without spending a CI job.
set -uo pipefail

ROOT=/mnt/d/unixnu-tb710fu-clean
SRC="$ROOT/.work/UniXNU/out/feeds/xnu-3199e8bc"
WORK=/tmp/seriestest

rm -rf "$WORK"
mkdir -p "$WORK"

# Copy the tree, excluding any git metadata so apply starts from pristine files.
( cd "$SRC" && find . -mindepth 1 -maxdepth 1 ! -name '.git' -exec cp -a {} "$WORK"/ \; )

cd "$WORK" || exit 1

ok=0
fail=0
failed_names=()

while IFS= read -r name; do
    # The series file is written with CRLF on this machine; strip the CR or every
    # lookup fails as if the patch were missing.
    name="${name%$'\r'}"
    [ -z "$name" ] && continue
    case "$name" in \#*) continue ;; esac
    patch="$ROOT/patches/xnu/$name"
    if [ ! -f "$patch" ]; then
        echo "MISSING $name"
        failed_names+=("$name")
        fail=$((fail + 1))
        continue
    fi
    if git apply --check "$patch" 2>/dev/null; then
        git apply "$patch" || { echo "APPLY-ERR $name"; fail=$((fail + 1)); continue; }
        ok=$((ok + 1))
    else
        echo "FAIL $name"
        failed_names+=("$name")
        fail=$((fail + 1))
    fi
done < "$ROOT/patches/xnu/series"

echo "----"
echo "applied=$ok failed=$fail"
if [ "$fail" -ne 0 ]; then
    printf 'failed: %s\n' "${failed_names[*]}"
    exit 1
fi
