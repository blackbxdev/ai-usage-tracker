import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage_tracker.updates import transaction as tx

OLD, NEW = 'v1.1.0', 'v1.2.0'


class Crash(BaseException):
    """Simulate losing the helper without normal error handling."""


class Service:
    def __init__(self, root: Path):
        self.root = root
        self.starts: list[str] = []
        self.stops = 0
        self.ready = True
        self.fail: set[str] = set()
        self.report = NEW
        self.responsive = True
        self.crash = ''

    def clean(self, directory: Path, tag: str) -> bool:
        return (directory / 'payload').read_text() == tag

    def dependencies(self, directory: Path) -> bool:
        return self.ready

    def stop(self) -> None:
        self.stops += 1
        if self.crash == 'before':
            raise Crash

    def start(self, timeout: float) -> tx.Health:
        tag = (self.root / 'current').readlink().name
        self.starts.append(tag)
        if self.crash == tag:
            raise Crash
        if tag in self.fail:
            raise TimeoutError('private error')
        return tx.Health(self.report, self.responsive) if tag == NEW else tx.Health(tag, True)


class TransactionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        releases = self.root / 'releases'
        releases.mkdir(0o700)
        for tag in (OLD, NEW):
            (releases / tag).mkdir(0o700)
            (releases / tag / 'payload').write_text(tag)
        self.current = self.root / 'current'
        self.current.symlink_to('releases/' + OLD)
        self.stage = tx.VerifiedStage(NEW, releases / NEW)
        self.service = Service(self.root)
        self.events: list[str] = []
        self.worker = tx.Transaction(self.root, self.service, self.events.append)

    def install(self) -> tx.Result:
        return self.worker.install(self.stage, confirmed_tag=NEW)

    def test_success(self) -> None:
        self.assertEqual(self.install().outcome, 'installed')
        self.assertEqual(self.current.resolve(), self.stage.directory)
        self.assertEqual(self.events, ['preflight', 'stop', 'switch', 'restart'])
        self.assertTrue((self.root / 'releases' / OLD).exists())
        self.assertEqual(self.worker.recover().outcome, 'idle')
        self.assertEqual(self.service.starts, [NEW])

    def test_requires_matching_confirmation(self) -> None:
        for confirmation in (None, '', OLD):
            result = self.worker.install(self.stage, confirmed_tag=confirmation)
            self.assertEqual(result.outcome, 'cancelled')
        self.assertEqual(self.service.stops, 0)

    def test_invalid_stale_or_misplaced_stage(self) -> None:
        for tag in (OLD, 'v1.0.0', 'v1.3.0', 'v1.2.0-beta', '../outside'):
            stage = tx.VerifiedStage(tag, self.stage.directory)
            self.assertEqual(self.worker.install(stage, confirmed_tag=tag).outcome, 'manual')
        self.assertEqual(self.service.stops, 0)

    def test_preflight_failures(self) -> None:
        self.service.ready = False
        self.assertEqual(self.install().outcome, 'manual')
        self.service.ready = True
        with patch('shutil.disk_usage') as usage:
            usage.return_value.free = 0
            self.assertEqual(self.install().outcome, 'manual')
        (self.current / 'payload').write_text('dirty')
        self.assertEqual(self.install().outcome, 'manual')
        self.assertEqual(self.service.stops, 0)
        self.assertEqual(self.current.readlink().name, OLD)

    def test_rejects_links_and_public_roots(self) -> None:
        self.root.chmod(0o755)
        self.assertEqual(self.install().outcome, 'manual')
        self.root.chmod(0o700)
        (self.stage.directory / 'link').symlink_to(self.root)
        self.assertEqual(self.install().outcome, 'manual')
        self.assertEqual(self.service.stops, 0)

    def test_busy(self) -> None:
        outcomes: list[str] = []
        worker = tx.Transaction(self.root, self.service, lambda _: outcomes.append(self.install().outcome))
        self.assertEqual(worker.install(self.stage, confirmed_tag=NEW).outcome, 'installed')
        self.assertEqual(set(outcomes), {'busy'})

    def test_wrong_version(self) -> None:
        self.service.report = OLD
        self.assertEqual(self.install().outcome, 'rolled_back')
        self.assertEqual(self.service.starts, [NEW, OLD])

    def test_disconnected_progress_cannot_block_rollback(self) -> None:
        def report(event: str) -> None:
            if event in ('restart', 'rollback'):
                raise BrokenPipeError

        self.service.fail = {NEW}
        worker = tx.Transaction(self.root, self.service, report)
        self.assertEqual(worker.install(self.stage, confirmed_tag=NEW).outcome, 'rolled_back')
        self.assertEqual(self.service.starts, [NEW, OLD])

    def test_changed_stage_after_stop_never_starts(self) -> None:
        def alter(event: str) -> None:
            if event == 'switch':
                (self.stage.directory / 'payload').write_text('changed')

        worker = tx.Transaction(self.root, self.service, alter)
        self.assertEqual(worker.install(self.stage, confirmed_tag=NEW).outcome, 'rolled_back')
        self.assertEqual(self.service.starts, [OLD])

    def test_no_pending_record_no_stop(self) -> None:
        with patch('os.fsync', side_effect=OSError):
            self.assertEqual(self.install().outcome, 'manual')
        self.assertEqual(self.service.stops, 0)
        self.assertEqual(self.worker.recover().outcome, 'idle')

    def fail_journal(self, *phases: tx.Phase) -> None:
        record = tx.Store.record

        def inject(store: tx.Store, change: tx.Switch, phase: tx.Phase) -> None:
            if phase in phases:
                raise OSError('private error')
            record(store, change, phase)

        self.enterContext(patch.object(tx.Store, 'record', inject))

    def test_restoring_write_failure_still_restarts(self) -> None:
        self.fail_journal(tx.Phase.RESTORING)
        self.service.fail = {NEW}
        self.assertEqual(self.install().outcome, 'rolled_back')
        self.assertEqual(self.worker.recover().outcome, 'idle')
        self.assertEqual(self.service.starts, [NEW, OLD])

    def test_pending_directory_sync_failure_does_not_authorize_recovery(self) -> None:
        with patch('os.fsync', side_effect=[None, OSError()]):
            self.assertEqual(self.install().outcome, 'manual')
        self.assertEqual(self.worker.recover().outcome, 'manual')
        self.assertEqual(self.service.stops, 0)

    def test_failed_restart_without_history_never_replays(self) -> None:
        self.fail_journal(tx.Phase.RESTORING, tx.Phase.FAILED)
        self.service.fail = {NEW, OLD}
        self.assertEqual(self.install().outcome, 'manual')
        fresh = tx.Transaction(self.root, self.service)
        self.assertEqual(fresh.recover().outcome, 'manual')
        self.assertEqual(fresh.install(self.stage, confirmed_tag=NEW).outcome, 'manual')
        self.assertEqual(self.service.starts, [NEW, OLD])

    def test_persistent_history_failure_after_health(self) -> None:
        self.fail_journal(tx.Phase.INSTALLED, tx.Phase.RESTORING, tx.Phase.ROLLED_BACK, tx.Phase.FAILED)
        result = self.install()
        self.assertIn(OLD, result.message)
        self.assertEqual(self.service.starts, [NEW, OLD])
        self.assertEqual(self.current.readlink().name, OLD)
        self.assertEqual(tx.Transaction(self.root, self.service).recover().outcome, 'manual')
        self.assertEqual(self.service.starts, [NEW, OLD])

    def test_installed_sync_failure_does_not_rollback_behind_committed_history(self) -> None:
        record = tx.Store.record

        def inject(store: tx.Store, change: tx.Switch, phase: tx.Phase) -> None:
            if phase == tx.Phase.INSTALLED:
                with patch('os.fsync', side_effect=[None, OSError()]):
                    record(store, change, phase)
            else:
                record(store, change, phase)

        with patch.object(tx.Store, 'record', inject):
            self.assertEqual(self.install().outcome, 'manual')
        self.assertEqual(self.worker.recover().outcome, 'idle')
        self.assertEqual(self.service.starts, [NEW])
        self.assertEqual(self.current.readlink().name, NEW)

    def test_recovery_without_journal_space_cannot_replay_restart(self) -> None:
        self.service.crash = NEW
        with self.assertRaises(Crash):
            self.install()
        self.service.crash = OLD
        with patch('tempfile.NamedTemporaryFile', side_effect=OSError):
            with self.assertRaises(Crash):
                self.worker.recover()
        self.service.crash = ''
        self.assertEqual(tx.Transaction(self.root, self.service).recover().outcome, 'manual')
        self.assertEqual(self.service.starts, [NEW, OLD])

    def test_final_history_failure_is_not_restart_failure(self) -> None:
        self.service.fail = {NEW}
        self.fail_journal(tx.Phase.ROLLED_BACK)
        result = self.install()
        self.assertIn('running', result.message)
        self.assertNotIn('rollback_failed', (self.root / 'transaction.log').read_text())
        self.assertEqual(self.worker.recover().outcome, 'manual')
        self.assertEqual(self.service.starts, [NEW, OLD])

    def test_unresponsive_ui(self) -> None:
        self.service.responsive = False
        self.assertEqual(self.install().outcome, 'rolled_back')
        self.assertEqual(self.current.readlink().name, OLD)

    def test_late_health(self) -> None:
        with patch.object(tx, 'monotonic', side_effect=[0, 100, 100, 101]):
            self.assertEqual(self.install().outcome, 'rolled_back')

    def test_failed_rollback_is_terminal_and_private(self) -> None:
        self.service.fail = {NEW, OLD}
        result = self.install()
        self.assertEqual(result.outcome, 'manual')
        self.assertIn(OLD, result.message)
        self.assertEqual(self.worker.recover().outcome, 'manual')
        self.assertEqual(self.install().outcome, 'manual')
        self.assertEqual(self.service.starts, [NEW, OLD])
        self.assertTrue(self.stage.directory.exists())
        journal = self.root / 'transaction.log'
        self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('private error', journal.read_text() + result.message)

    def check_crash(self, point: str, selected: str) -> None:
        self.service.crash = point
        with self.assertRaises(Crash):
            self.install()
        self.assertEqual(self.current.readlink().name, selected)
        self.service.crash = ''
        fresh = tx.Transaction(self.root, self.service)
        self.assertEqual(fresh.recover().outcome, 'rolled_back')
        self.assertEqual(fresh.recover().outcome, 'idle')
        self.assertEqual(self.current.readlink().name, OLD)
        self.assertEqual(self.service.starts.count(OLD), 1)

    def test_crash_before_switch(self) -> None:
        self.check_crash('before', OLD)

    def test_crash_after_switch(self) -> None:
        self.check_crash(NEW, NEW)

    def test_crash_during_rollback_never_retries(self) -> None:
        self.service.fail = {NEW}
        self.service.crash = OLD
        with self.assertRaises(Crash):
            self.install()
        self.assertEqual(self.worker.recover().outcome, 'manual')
        self.assertEqual(self.service.starts, [NEW, OLD])

    def test_bad_journal_fails_closed(self) -> None:
        journal = self.root / 'transaction.log'
        journal.touch(0o600)
        journal.write_text('1 ../../bad v1.2.0 pending')
        self.assertEqual(self.worker.recover().outcome, 'manual')
        self.assertEqual(self.install().outcome, 'manual')
        self.assertEqual(self.service.stops, 0)
