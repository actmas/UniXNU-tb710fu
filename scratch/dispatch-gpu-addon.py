"""Dispatch the GPU addon workflow over the REST API.

The GPU addon is where the memoryless patch actually has to compile: the kernel
build never touches NativeBridgeMetalFrontend.mm. This dispatches with
publish=true so the result is a device that WindowServer can match, which is what
the tablet needs.

Credentials come from `git credential fill`, matching the other scratch scripts;
nothing is printed.
"""
import json
import subprocess
import sys
import urllib.error
import urllib.request

REPO = 'limingerf/UniXNU-tb710fu'
WORKFLOW = 'macos-gpu-addon.yml'
REF = 'codex/tb710fu-display-input-stability'


def token():
    out = subprocess.run(
        ['git', 'credential', 'fill'],
        input='protocol=https\nhost=github.com\n\n',
        capture_output=True, text=True, check=True).stdout
    for line in out.splitlines():
        if line.startswith('password='):
            return line[len('password='):]
    raise SystemExit('no password in git credential output')


def api(url, payload=None, bearer=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method='POST' if data else 'GET')
    req.add_header('Accept', 'application/vnd.github+json')
    req.add_header('Authorization', 'Bearer ' + bearer)
    req.add_header('X-GitHub-Api-Version', '2022-11-28')
    if data:
        req.add_header('Content-Type', 'application/json')
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read().decode()
        return r.status, (json.loads(body) if body.strip() else {})


tok = token()
url = f'https://api.github.com/repos/{REPO}/actions/workflows/{WORKFLOW}/dispatches'

try:
    status, _ = api(url, {'ref': REF, 'inputs': {'publish': 'true'}}, tok)
except urllib.error.HTTPError as e:
    print('dispatch failed:', e.code, e.read().decode()[:300])
    sys.exit(1)

print('dispatched', WORKFLOW, 'on', REF, 'publish=true  status=', status)

# Report the newest run so the caller can poll it.
runs_url = (f'https://api.github.com/repos/{REPO}/actions/workflows/'
            f'{WORKFLOW}/runs?per_page=3')
_, payload = api(runs_url, None, tok)
for run in payload.get('workflow_runs', [])[:3]:
    print(f"  run {run['id']}  {run['status']}  {run['head_sha'][:8]}  {run['created_at']}")
