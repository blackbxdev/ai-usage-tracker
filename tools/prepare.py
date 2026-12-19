import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import closing
from http.client import HTTPSConnection
from pathlib import Path

from ai_usage_tracker.updates import keyless, release
from ai_usage_tracker.updates.versions import parse
from ai_usage_tracker.version import VERSION

REPO = 'blackbxdev/ai-usage-tracker'
TAG = 'v' + VERSION


def api(path: str, data: bytes | None = None, *, upload: bool = False):
    host = 'uploads.github.com' if upload else 'api.github.com'
    headers = {'Authorization': 'Bearer ' + os.environ['GH_TOKEN'], 'User-Agent': 'AI Usage Tracker',
               'Content-Type': 'application/octet-stream' if upload else 'application/json'}
    with closing(HTTPSConnection(host, timeout=30)) as conn:
        conn.request('GET' if data is None else 'POST', f'/repos/{REPO}/{path}', data, headers)
        with conn.getresponse() as response:
            if response.status != (200 if data is None else 201):
                raise RuntimeError(f'GitHub request failed: {response.status}')
            return json.loads(response.read(8 << 20))


def approved() -> str:
    env = os.environ
    inputs = json.loads(Path(env['GITHUB_EVENT_PATH']).read_bytes())['inputs']
    sha = env['GITHUB_SHA']
    parse(TAG)
    if (env['GITHUB_REPOSITORY'] != REPO or env['GITHUB_REF'] != 'refs/heads/main'
            or env['GITHUB_EVENT_NAME'] != 'workflow_dispatch' or env['GITHUB_RUN_ATTEMPT'] != '1'
            or env['GITHUB_ACTOR'] != 'blackbxdev' or env['GITHUB_TRIGGERING_ACTOR'] != 'blackbxdev'
            or not re.fullmatch('[0-9a-f]{40}', sha) or inputs != {'tag': TAG, 'commit': sha}
            or release.git('rev-parse', 'HEAD').decode().strip() != sha):
        raise ValueError('Require owner dispatch at approved main SHA and version')
    return sha


def available(sha: str) -> None:
    if api('git/matching-refs/tags/' + TAG) != []:
        raise ValueError('Tag already exists or overlaps')
    for page in range(1, 101):
        rows = api(f'releases?per_page=100&page={page}')
        if not isinstance(rows, list) or any(row['tag_name'] == TAG for row in rows):
            raise ValueError('Cannot establish unused release')
        if len(rows) < 100:
            break
    else:
        raise ValueError('Incomplete release listing')
    if api('git/ref/heads/main')['object']['sha'] != sha:
        raise ValueError('main moved')


def sign(manifest: bytes) -> bytes:
    binary, _ = keyless.dependencies()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / 'manifest').write_bytes(manifest)
        env = {name: os.environ[name] for name in ('ACTIONS_ID_TOKEN_REQUEST_URL',
               'ACTIONS_ID_TOKEN_REQUEST_TOKEN', 'GITHUB_ACTIONS', 'HOME', 'PATH')}
        subprocess.run([binary, 'sign-blob', '--yes', '--oidc-provider', 'github-actions',
                        '--bundle', 'bundle.json', 'manifest'], cwd=path, env=env,
                       stdin=subprocess.DEVNULL, timeout=120, check=True)
        with (path / 'bundle.json').open('rb') as bundle:
            return bundle.read(keyless.LIMIT + 1)


def draft(sha: str, archive: bytes, proof: bytes) -> None:
    manifest = release.manifest_bytes(TAG, archive)
    keyless.verify(manifest, proof, commit=sha)
    available(sha)
    ref = 'refs/tags/' + TAG
    created = api('git/refs', json.dumps(dict(ref=ref, sha=sha)).encode())
    if created['ref'] != ref or created['object']['sha'] != sha:
        raise RuntimeError('Unexpected tag')
    record = api('releases', json.dumps(dict(tag_name=TAG, target_commitish=sha, name=TAG,
                                              draft=True, prerelease=False)).encode())
    number = record['id']
    if (type(number) is not int or number <= 0 or record['draft'] is not True
            or record['tag_name'] != TAG or record['assets'] != []):
        raise RuntimeError('Expected new empty draft')
    for suffix, content in (('.json', manifest), ('.sigstore.json', proof), ('', archive)):
        name = f'ai-usage-tracker-{TAG}.tar{suffix}'
        asset = api(f'releases/{number}/assets?name={name}', content, upload=True)
        if (asset['name'] != name or asset['state'] != 'uploaded' or asset['size'] != len(content)
                or asset['digest'] != 'sha256:' + hashlib.sha256(content).hexdigest()):
            raise RuntimeError('Asset mismatch; do not publish')


def prepare(action: str) -> None:
    sha = approved()
    available(sha)
    release.git('tag', TAG, sha)
    archive = release.package(TAG)
    with tempfile.TemporaryDirectory() as tmp:
        release._stage(bytearray(archive), Path(tmp))
    if action == 'check':
        return
    if action == 'sign':
        manifest = release.manifest_bytes(TAG, archive)
        available(sha)
        proof = sign(manifest)
        keyless.verify(manifest, proof, commit=sha)
        with Path(os.environ['GITHUB_OUTPUT']).open('a') as output:
            print('proof=' + base64.b64encode(proof).decode('ascii'), file=output)
    elif action == 'draft':
        draft(sha, archive, base64.b64decode(os.environ['PROOF'], validate=True))
    else:
        raise ValueError('Unexpected operation')


if __name__ == '__main__':
    prepare(sys.argv[1])
