"""Fetch the failing log lines for a run so the real error is visible."""
import json
import subprocess
import sys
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


def raw(url):
    # The log endpoint 302s to signed Azure blob storage. Follow the redirect
    # WITHOUT the Authorization header: the signature is in the URL and the
    # bearer token makes the blob request fail with 401.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(url)
    req.add_header('Authorization', 'Bearer ' + TOK)
    try:
        with opener.open(req, timeout=120) as r:
            return r.read().decode(errors='replace')
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            loc = e.headers['Location']
            with urllib.request.urlopen(urllib.request.Request(loc), timeout=120) as r:
                return r.read().decode(errors='replace')
        raise


jobs = get(f'repos/{REPO}/actions/runs/{RUN}/jobs')
for job in jobs['jobs']:
    if job['conclusion'] == 'success':
        continue
    print(f"job {job['name']} = {job['conclusion']}")
    for step in job.get('steps', []):
        if step.get('conclusion') not in (None, 'success', 'skipped'):
            print(f"  step: {step['name']}")
    for jid in [job['id']]:
        logs = raw(f'https://api.github.com/repos/{REPO}/actions/jobs/{jid}/logs')
        lines = logs.splitlines()
        # print the tail plus anything that looks like an error
        keys = ('error:', 'Error:', 'FAILED', 'failed', 'Traceback',
                'SystemExit', 'exit code', 'not apply', 'patch')
        hits = [l for l in lines if any(k in l for k in keys)]
        print('  --- error-like lines ---')
        for l in hits[-40:]:
            print('   ', l[:220])
        print('  --- tail ---')
        for l in lines[-30:]:
            print('   ', l[:220])
