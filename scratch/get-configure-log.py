"""Print the meson configure log the Turnip build writes when setup fails.

build-turnip-darwin.py captures meson output to
.cache/mesa-tu-<target>-configure.log inside the framework and only prints the
path, so the failure reason is not in the job log. Read it from the uploaded
artifact when the workflow keeps one; otherwise report what is available.
"""
import io
import json
import subprocess
import sys
import urllib.request
import zipfile

REPO = 'limingerf/UniXNU-tb710fu'
RUN = sys.argv[1] if len(sys.argv) > 1 else ''


def token():
    out = subprocess.run(['git', 'credential', 'fill'],
                         input='protocol=https\nhost=github.com\n\n',
                         capture_output=True, text=True, check=True).stdout
    for line in out.splitlines():
        if line.startswith('password='):
            return line[len('password='):]
    raise SystemExit('no token')


TOK = token()


def get(path):
    req = urllib.request.Request('https://api.github.com/' + path)
    req.add_header('Accept', 'application/vnd.github+json')
    req.add_header('Authorization', 'Bearer ' + TOK)
    req.add_header('X-GitHub-Api-Version', '2022-11-28')
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


arts = get(f'repos/{REPO}/actions/runs/{RUN}/artifacts')
print('artifacts:')
for a in arts['artifacts']:
    print(f"  {a['name']}  {a['size_in_bytes']} bytes  id={a['id']}")

if not arts['artifacts']:
    print('no artifacts; the configure log stays inside the runner')
    sys.exit(0)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


for a in arts['artifacts']:
    url = f"https://api.github.com/repos/{REPO}/actions/artifacts/{a['id']}/zip"
    opener = urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(url)
    req.add_header('Authorization', 'Bearer ' + TOK)
    try:
        with opener.open(req, timeout=120) as r:
            data = r.read()
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            with urllib.request.urlopen(urllib.request.Request(e.headers['Location']),
                                        timeout=300) as r:
                data = r.read()
        else:
            raise
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        print(f"\n{a['name']}: {len(names)} entries")
        wanted = [n for n in names if 'configure' in n.lower() or n.endswith('.log')]
        for n in wanted[:20]:
            print(f'  - {n}')
        for n in wanted:
            if 'configure' not in n.lower():
                continue
            print(f'\n--- {n} ---')
            text = z.read(n).decode(errors='replace')
            print(text[-6000:])
