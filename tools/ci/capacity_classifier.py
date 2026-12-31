"""Offline DMG capacity signature, never authorization to rerun a job.

Inputs are bounded, duplicate-key-free JSON projections, not webhook payloads.
The trusted collector must preserve exact types, bind the original PR at run
creation, establish continuous open history and supply independent event/latest
and ordered attempt reads. Complete means all pages including competing runs,
jobs and linked check annotations, with no errors or ambiguous observations.

A separate trusted ledger must attest unseen delivery for this run/attempt/job,
all retries used across the PR revision and precisely which prior ARM job reruns
the controller initiated and confirmed. Never infer this from actors or job data.
Unknown or pending writes must not be recorded as unseen. This pure comparison
cannot authenticate inputs, guarantee freshness, claim work or detect replay of
identical snapshots. See test_portable_capacity_classifier for the closed schema.
"""

import re
from typing import Final, NamedTuple

type Json = str | int | float | bool | None | list[Json] | dict[str, Json]
REPO: Final = 1498965022
BASE: Final = 'integration/v3-cross-platform'
ARM: Final = 'Build and verify DMG / macos-arm64'
INTEL: Final = 'Build and verify DMG / macos-x64'
FAILURE: Final = 'The job was not acquired by Runner of type hosted even after multiple attempts'
NOTICE: Final = ('Due to capacity constraints, jobs targeting macOS arm64 runners '
                 'may experience longer queue times.')


class Decision(NamedTuple):
    reason: str
    candidate_job_id: int | None = None


class _InvalidEvidence(Exception):
    pass


def _record(value: Json) -> dict[str, Json]:
    if type(value) is not dict:
        raise _InvalidEvidence
    return value


def _rows(value: Json, count: int) -> list[dict[str, Json]]:
    if type(value) is not list or len(value) != count:
        raise _InvalidEvidence
    return [_record(row) for row in value]


def _identifier(value: Json) -> int:
    if type(value) is not int or not 0 < value < 2**63:
        raise _InvalidEvidence
    return value


def _exact(value: Json, expected: Json) -> bool:
    if value is expected:
        return True
    if type(value) is not type(expected):
        return False
    if isinstance(expected, dict) and isinstance(value, dict):
        return value.keys() == expected.keys() and all(
            _exact(value[key], item) for key, item in expected.items())
    if isinstance(expected, list) and isinstance(value, list):
        return len(value) == len(expected) and all(_exact(a, b) for a, b in zip(value, expected))
    return value == expected


def _revision(value: Json) -> dict[str, Json]:
    pr = _record(value)
    ref = pr['head_ref']
    if (not isinstance(ref, str) or ref in (BASE, 'HEAD')
            or not re.fullmatch(r'[A-Za-z0-9_][\w./-]{0,254}', ref, re.ASCII)
            or '..' in ref or ref.endswith('.') or any(
                not part or part.startswith('.') or part.endswith('.lock') for part in ref.split('/'))):
        raise _InvalidEvidence
    for key in ('head_sha', 'base_sha'):
        sha = pr[key]
        if not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{40}', sha) or sha == '0' * 40:
            raise _InvalidEvidence
    expected = dict(id=_identifier(pr['id']), number=_identifier(pr['number']), head_ref=ref,
                    head_sha=pr['head_sha'], base_sha=pr['base_sha'], base_ref=BASE,
                    head_repo=REPO, base_repo=REPO)
    if not _exact(pr, expected):
        raise _InvalidEvidence
    return pr


def _capacity_jobs(row: dict[str, Json], run: dict[str, Json]) -> tuple[int, int]:
    first, second = _rows(row['jobs'], 2)
    arm, intel = (first, second) if first['name'] == ARM else (second, first)
    job, sibling = _identifier(arm['id']), _identifier(intel['id'])
    common = dict(run_id=run['id'], head_sha=run['head_sha'], attempt=run['attempt'], status='completed')
    if not _exact(arm, dict(common, id=job, check_id=job, name=ARM, labels=['macos-15'],
                            conclusion='cancelled', runner_id=0, runner_group_id=0,
                            runner_name='', runner_group_name='', steps=[])):
        raise _InvalidEvidence
    if not _exact(intel, dict(common, id=sibling, name=INTEL, labels=['macos-15-intel'],
                              conclusion='success')):
        raise _InvalidEvidence
    annotations = _record(row['check'])['annotations']
    pair = [dict(path='.github', level='failure', message=FAILURE),
            dict(path='.github', level='notice', message=NOTICE)]
    if annotations != pair and annotations != pair[::-1]:
        raise _InvalidEvidence
    check = dict(id=job, name=ARM, suite_id=run['suite_id'], head_sha=run['head_sha'],
                 app_id=15368, app_slug='github-actions', status='completed',
                 conclusion='cancelled', annotations_count=2, annotations=annotations)
    if not _exact(row, dict(run=run, total_count=2, jobs=row['jobs'], check=check)):
        raise _InvalidEvidence
    return job, sibling


def classify(evidence: Json, ledger: Json) -> Decision:
    """Return only a fixed reason and, for a full match, the latest ARM ID."""
    try:
        data = _record(evidence)
        pr = _revision(data['original'])
        event = _record(data['event'])
        number = _identifier(event['attempt'])
        if number > 2:
            return Decision('budget-exhausted')
        run_id = _identifier(event['id'])
        run: dict[str, Json] = dict(
            id=run_id, repo=REPO, event='pull_request', head_sha=pr['head_sha'], prs=[pr],
            workflow_id=474836642, name='Native macOS disk image', status='completed',
            path='.github/workflows/macos-dmg.yml', conclusion='failure', attempt=number,
            suite_id=_identifier(event['suite_id']),
        )
        attempts = _rows(data['attempts'], number)
        if not _exact(data, dict(trigger='workflow_run.completed', controller_attempt=1, original=pr,
                                 current=dict(pr, state='open', merged=False), event=run, latest=run,
                                 attempts=data['attempts'], complete=True, competing_runs=[],
                                 continuous_open=True)):
            return Decision('source-mismatch')
        jobs = [_capacity_jobs(row, dict(run, attempt=n)) for n, row in enumerate(attempts, 1)]
        if len({job for pair in jobs for job in pair}) != 2 * number:
            return Decision('duplicate-job')
        candidate = jobs[-1][0]
        if not _exact(ledger, dict(pr=pr, run_id=run_id, attempt=number, job_id=candidate,
                                   delivery='unseen', retries_used=number - 1,
                                   controller_jobs=[arm for arm, _ in jobs[:-1]])):
            return Decision('ledger-mismatch')
        return Decision('capacity', candidate)
    except (KeyError, _InvalidEvidence):
        return Decision('invalid-evidence')
