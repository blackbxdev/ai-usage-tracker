import base64
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from ai_usage_tracker.updates import beta, keyless, release
from ai_usage_tracker.updates.versions import parse
from ai_usage_tracker.version import VERSION
from .prepare import api, sign

TARGET = 'v2.4.0'


def approved() -> str:
    env = os.environ
    sha = env['GITHUB_SHA']
    if (env['GITHUB_REPOSITORY'] != beta.REPO or env['GITHUB_REF'] != 'refs/heads/develop'
            or env['GITHUB_EVENT_NAME'] != 'push' or env['GITHUB_RUN_ATTEMPT'] != '1'
            or not re.fullmatch('[0-9a-f]{40}', sha)
            or release.git('rev-parse', 'HEAD').decode().strip() != sha
            or api('git/ref/heads/develop')['object']['sha'] != sha):
        raise ValueError('Expected current develop push')
    if not any(pr['merged_at'] and pr['merge_commit_sha'] == sha and pr['base']['ref'] == 'develop'
               and pr['base']['repo']['full_name'] == beta.REPO for pr in api(f'commits/{sha}/pulls')):
        raise ValueError('Expected a merged PR')
    return sha


def package(sha: str, number: str) -> tuple[beta.Build, bytes]:
    if parse(TARGET) <= parse('v' + VERSION):
        raise ValueError('Review the next Beta target before publishing')
    tag = f'{TARGET}-beta.{number}'
    files = release.source_files(sha)
    files['ai_usage_tracker/version.py'] = f"VERSION = '{tag[1:]}'\n".encode()
    files['ai_usage_tracker/build.sha'] = sha.encode()
    data = release.archive(files)
    summary = release.git('show', '-s', '--format=%s%n%b', sha).decode().strip()[:1500]
    notes = f'## {tag}\n\n{summary}'
    return beta.Build(tag, sha, len(data), hashlib.sha256(data).hexdigest(), notes), data


def encode(data: bytes) -> str:
    return base64.b64encode(data).decode('ascii')


def publish(build: beta.Build, data: bytes, proofs: tuple[bytes, bytes]) -> None:
    metadata, archive = proofs
    keyless.verify_beta(build.encode(), metadata, build.commit)
    build.verify(data, archive)
    parent = api('git/ref/heads/beta-feed')['object']['sha']
    feed = json.dumps([encode(build.encode()), encode(metadata)]).encode()
    tree = []
    for name, content in [('latest.json', feed), (build.artifact, data),
                          (build.artifact + '.sigstore.json', archive)]:
        blob = api('git/blobs', json.dumps(dict(content=encode(content), encoding='base64')).encode())
        tree.append(dict(path=name, mode='100644', type='blob', sha=blob['sha']))
    snapshot = api('git/trees', json.dumps(dict(tree=tree)).encode())
    change = dict(message=build.tag, tree=snapshot['sha'], parents=[parent])
    commit = api('git/commits', json.dumps(change).encode())
    if approved() != build.commit:
        raise ValueError('Stale build')
    subprocess.run(['gh', 'api', '--method', 'PATCH', f'repos/{beta.REPO}/git/refs/heads/beta-feed',
                    '-f', 'sha=' + commit['sha'], '-F', 'force=false'], check=True, timeout=30)


if __name__ == '__main__':
    build, data = package(approved(), os.environ['GITHUB_RUN_NUMBER'])
    if sys.argv[1:] == ['sign']:
        with Path(os.environ['GITHUB_OUTPUT']).open('a') as output:
            print('metadata=' + encode(sign(build.encode())), file=output)
            print('archive=' + encode(sign(data)), file=output)
    elif sys.argv[1:] == ['publish']:
        publish(build, data, (base64.b64decode(os.environ['METADATA'], validate=True),
                              base64.b64decode(os.environ['ARCHIVE'], validate=True)))
    elif sys.argv[1:] != ['check']:
        raise SystemExit('Expected check, sign or publish')
