"""Frozen public observations; PR IDs, refs, suite and ledger are synthetic."""

import unittest
from copy import deepcopy

from tools.ci.capacity_classifier import classify


def snapshot(number: int = 75, attempt: int = 1) -> tuple[dict, dict]:
    head, run_id, job_id = '75c0ddd40797f15b768387b23f207a436b568863', 53034470022, 164218607238
    if number == 77:
        head, run_id, job_id = '464f1aaeeaa6ab8b24803973b1bb3dc9b0565ff2', 53038664296, 164232442650
    pr = dict(id=9000 + number, number=number, head_repo=1498965022, base_repo=1498965022,
              head_ref='feature/example', base_ref='integration/v3-cross-platform',
              head_sha=head, base_sha='be4ace767133553743e19518c20299bf75685b91')
    run = dict(id=run_id, repo=1498965022, event='pull_request', head_sha=head, prs=[pr.copy()],
               workflow_id=474836642, name='Native macOS disk image', status='completed',
               path='.github/workflows/macos-dmg.yml', conclusion='failure', attempt=attempt,
               suite_id=500)
    history = []
    for n in range(1, attempt + 1):
        common = dict(run_id=run_id, head_sha=head, attempt=n, status='completed')
        arm = dict(common, id=job_id + n - 1, name='Build and verify DMG / macos-arm64',
                   labels=['macos-15'], conclusion='cancelled', runner_id=0, runner_name='',
                   runner_group_id=0, runner_group_name='', steps=[], check_id=job_id + n - 1)
        intel = dict(common, id=164218607610 + n - 1, name='Build and verify DMG / macos-x64',
                     labels=['macos-15-intel'], conclusion='success')
        check = dict(id=arm['id'], name=arm['name'], suite_id=500, head_sha=head,
                     app_id=15368, app_slug='github-actions', status='completed',
                     conclusion='cancelled', annotations_count=2, annotations=[
                         dict(path='.github', level='failure', message=
                              'The job was not acquired by Runner of type hosted even after multiple attempts'),
                         dict(path='.github', level='notice', message=
                              'Due to capacity constraints, jobs targeting macOS arm64 runners '
                              'may experience longer queue times.'),
                     ])
        if number == 77:
            arm.update(runner_id=1000003998, steps=['step'] * 17, conclusion='failure')
            check.update(conclusion='failure', annotations_count=0, annotations=[])
        history.append(dict(run=deepcopy(run) | {'attempt': n}, jobs=[arm, intel],
                            total_count=2, check=check))
    evidence = dict(trigger='workflow_run.completed', controller_attempt=1, original=pr,
                    current=dict(pr, state='open', merged=False), event=run, latest=deepcopy(run),
                    attempts=history, complete=True, competing_runs=[], continuous_open=True)
    ledger = dict(pr=pr.copy(), run_id=run_id, attempt=attempt, job_id=job_id + attempt - 1,
                  delivery='unseen', retries_used=attempt - 1, controller_jobs=[])
    return evidence, ledger


class CapacityClassifier(unittest.TestCase):
    def test_75_before_retry_then_stale(self) -> None:
        data, ledger = snapshot()
        data['attempts'][0]['check']['annotations'].reverse()
        data['attempts'][0]['jobs'].reverse()
        before = deepcopy(data)
        self.assertEqual(classify(data, ledger), ('capacity', 164218607238))
        self.assertEqual(data, before)
        data['latest'].update(attempt=2, conclusion='success')
        self.assertIsNone(classify(data, ledger).candidate_job_id)

    def test_77_executed_failure_even_before_head_changed(self) -> None:
        data, ledger = snapshot(77)
        self.assertIsNone(classify(data, ledger).candidate_job_id)
        data['current']['head_sha'] = 'c4b784a8bb07c252abea54603695ef0772257c36'
        self.assertIsNone(classify(data, ledger).candidate_job_id)

    def test_deny_independent_changes(self) -> None:
        data, ledger = snapshot()
        attempt = data['attempts'][0]
        arm, intel = attempt['jobs']
        check = attempt['check']
        annotations = check['annotations']
        for record, changes in [
            (data, dict(trigger='push', controller_attempt=2, complete=1, continuous_open=False,
                        competing_runs=[1], attempts=[])),
            (data['original'], dict(base_repo=1, head_repo=1, head_ref='', base_sha='invalid')),
            (data['current'], dict(id=1, number=1, state='closed', merged=True, head_sha='a'*40,
                                   base_ref='develop', base_sha='b'*40)),
            (data['event'], dict(repo=1, event='workflow_dispatch', workflow_id=1, name='DMG',
                                 path='other.yml', prs=[], conclusion='cancelled', attempt=True)),
            (data['latest'], dict(id=1, attempt=2, status='queued')),
            (attempt, dict(total_count=3, jobs=[arm, arm])),
            (arm, dict(id=True, check_id=1, labels=['macos-latest'], name='ARM', steps=[{}],
                       runner_id=False, runner_group_id=0.0, runner_name='any', runner_group_name='x',
                       conclusion='timed_out', attempt=2, head_sha='c'*40, run_id=1)),
            (intel, dict(conclusion='skipped', status='queued', labels=[], id=arm['id'])),
            (check, dict(app_id=1, app_slug='other', id=1, suite_id=2, head_sha='d'*40,
                         conclusion='failure', annotations_count=3, annotations=annotations[1:])),
            (annotations[0], dict(message='changed', level='notice', path='other')),
            (ledger, dict(delivery='duplicate', retries_used=2, run_id=1, job_id=1, attempt=2)),
        ]:
            for key, value in changes.items():
                old = record.pop(key)
                for replacement in [None, value]:
                    with self.subTest(key=key, missing=replacement is None):
                        if replacement is not None:
                            record[key] = replacement
                        result = classify(data, ledger)
                        self.assertIsNone(result.candidate_job_id)
                        self.assertLessEqual(len(result.reason), 32)
                record[key] = old

    def test_agreement_alone_does_not_establish_scope(self) -> None:
        for field, value in [('event', 'push'), ('workflow_id', 1), ('name', 'DMG'),
                             ('path', 'other.yml'), ('conclusion', 'success')]:
            with self.subTest(field=field):
                data, ledger = snapshot()
                for run in [data['event'], data['latest'], data['attempts'][0]['run']]:
                    run[field] = value
                self.assertIsNone(classify(data, ledger).candidate_job_id)

    def test_ambiguous_history(self) -> None:
        data, ledger = snapshot(attempt=2)
        ledger['controller_jobs'] = [164218607238]
        first, last = data['attempts']
        for history in [[last], [last, first], [first, first], [first, last, last]]:
            self.assertIsNone(classify(dict(data, attempts=history), ledger).candidate_job_id)
        for delivery in ['pending', 'unknown', 'duplicate']:
            self.assertIsNone(classify(data, dict(ledger, delivery=delivery)).candidate_job_id)

    def test_second_requires_independent_history_and_capacity_on_both(self) -> None:
        data, ledger = snapshot(attempt=2)
        for jobs in [[], ['github-actions'], ['manual'], [123], None]:
            with self.subTest(jobs=jobs):
                self.assertIsNone(classify(data, dict(ledger, controller_jobs=jobs)).candidate_job_id)
        ledger['controller_jobs'] = [164218607238]
        self.assertEqual(classify(data, ledger), ('capacity', 164218607239))
        data['attempts'][0]['jobs'][0]['runner_id'] = 1
        self.assertIsNone(classify(data, ledger).candidate_job_id)

    def test_budget_terminal_and_missing_inputs(self) -> None:
        data, ledger = snapshot(attempt=3)
        ledger['controller_jobs'] = [164218607238, 164218607239]
        self.assertIsNone(classify(data, ledger).candidate_job_id)
        for invalid in [None, [], {}, 'text', 1]:
            self.assertIsNone(classify(invalid, ledger).candidate_job_id)
            self.assertIsNone(classify(snapshot()[0], invalid).candidate_job_id)
