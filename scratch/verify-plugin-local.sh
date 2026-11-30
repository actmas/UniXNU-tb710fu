#!/usr/bin/env bash
# Local (no device) checks of the memoryless plugin against the pl86 plugin.
set -uo pipefail
cd /mnt/d/unixnu-tb710fu-clean
for f in check-codesign compare-symbols compare-loadcmds; do
  echo "##### $f"
  python3 - "scratch/$f.py" "/tmp/$f.py" <<'EOF'
import sys
src = open(sys.argv[1], encoding='utf-8').read().replace('\r', '')
src = src.replace('D:\\unixnu-tb710fu-clean', '/mnt/d/unixnu-tb710fu-clean').replace('\\', '/')
open(sys.argv[2], 'w').write(src)
EOF
  python3 "/tmp/$f.py" 2>&1 | tail -60
done
