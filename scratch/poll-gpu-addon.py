"""Poll the GPU addon run and report the outcome plus the artifact name."""
import json
import subprocess
import sys
import time
import urllib.request

REPO = 'limingerf/UniXNU-tb710fu'
RUN = sys.argv[1] if len(sys.argv) > 1 else '46197595213'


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


deadline = time.time() + 3600
last = None
while time.time() < deadline:
    run = get(f'repos/{REPO}/actions/runs/{RUN}')
    state = f"{run['status']}/{run['conclusion']}"
    if state != last:
        print('  ' + state, flush=True)
        last = state
    if run['status'] == 'completed':
        print('conclusion =', run['conclusion'])
        if run['conclusion'] != 'success':
            jobs = get(f"repos/{REPO}/actions/runs/{RUN}/jobs")
            for job in jobs['jobs']:
                for step in job.get('steps', []):
                    if step.get('conclusion') not in (None, 'success', 'skipped'):
                        print(f"  failed step: {job['name']} / {step['name']}")
            sys.exit(2)
        arts = get(f'repos/{REPO}/actions/runs/{RUN}/artifacts')
        for a in arts['artifacts']:
            print(f"  artifact {a['name']}  {a['size_in_bytes']} bytes  id={a['id']}")
        sys.exit(0)
    time.sleep(15)

print('timed out waiting for the run')
sys.exit(3)
