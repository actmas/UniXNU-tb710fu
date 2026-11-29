"""Download the GPU addon artifact and confirm the memoryless fix is inside.

The whole point of the build was to produce a payload carrying the
patches/adreno-metal/0002 change. Checking the plugin binary for the one-shot note
string proves the patch compiled into the code that ships, rather than merely
applying to the source tree.
"""
import io
import json
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO = 'limingerf/UniXNU-tb710fu'
RUN = sys.argv[1] if len(sys.argv) > 1 else '46205640765'
OUT = Path(r'D:\unixnu-tb710fu-clean\out')


def token():
    out = subprocess.run(['git', 'credential', 'fill'],
                         input='protocol=https\nhost=github.com\n\n',
                         capture_output=True, text=True, check=True).stdout
    for line in out.splitlines():
        if line.startswith('password='):
            return line[len('password='):]
    raise SystemExit('no token')


TOK = token()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api(path):
    r = urllib.request.Request('https://api.github.com/' + path)
    r.add_header('Authorization', 'Bearer ' + TOK)
    r.add_header('Accept', 'application/vnd.github+json')
    with urllib.request.urlopen(r, timeout=60) as resp:
        return json.loads(resp.read().decode())


arts = api(f'repos/{REPO}/actions/runs/{RUN}/artifacts')['artifacts']
if not arts:
    raise SystemExit('no artifacts on this run')

dest = OUT / f'gpu-addon-{RUN}'
dest.mkdir(parents=True, exist_ok=True)

for a in arts:
    url = f"https://api.github.com/repos/{REPO}/actions/artifacts/{a['id']}/zip"
    opener = urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(url)
    req.add_header('Authorization', 'Bearer ' + TOK)
    try:
        with opener.open(req, timeout=120) as resp:
            data = resp.read()
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            with urllib.request.urlopen(urllib.request.Request(e.headers['Location']),
                                        timeout=600) as resp:
                data = resp.read()
        else:
            raise
    z = zipfile.ZipFile(io.BytesIO(data))
    z.extractall(dest)
    print(f"{a['name']}: {len(z.namelist())} entries -> {dest}")
    for n in z.namelist():
        info = z.getinfo(n)
        print(f"  {info.file_size:10} {n}")

# Look for the note the patch prints, inside the packaged plugin.
needle = b'memoryless textures are made private'
found = []
for p in dest.rglob('*'):
    if not p.is_file():
        continue
    try:
        blob = p.read_bytes()
    except OSError:
        continue
    if needle in blob:
        found.append((p, blob.count(needle)))

print()
if found:
    for p, n in found:
        print(f'MEMORYLESS FIX PRESENT in {p.name} ({p.stat().st_size} bytes, {n} match)')
else:
    print('MEMORYLESS FIX NOT FOUND in the packaged plugin')
    sys.exit(2)
