import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage_tracker import config
from ai_usage_tracker.updates import guided, download
from ai_usage_tracker.updates.transaction import Health
from ai_usage_tracker.updates import helper, keyless, manage, recovery, release, verification
from ai_usage_tracker.updates.transaction_store import Phase, Switch, UnsafeLayout, locked


class BootstrapRefresh(unittest.TestCase):
    def setUp(self) -> None:
        root = self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(root / 'config')))
        config.save_config({'version': 1, 'appearance': {'font_size': 17}})
        self.bootstrap = root / 'bootstrap'
        self.bootstrap.mkdir(0o700)
        old = {'ai_usage_tracker/version.py': b"VERSION = '2.2.0'\n", 'ai_usage_tracker/__main__.py': b'pass\n',
               'ai_usage_tracker/updates/helper.py': b'# original\n'}
        verification._stage(bytearray(release.archive(old)), self.bootstrap)
        self.change = Switch('v2.2.0', 'v2.2.1')
        self.current = root / 'releases' / self.change.new
        self.current.parent.mkdir(0o700)
        self.current.mkdir(0o700)
        self.archive = release.archive({**old, 'ai_usage_tracker/version.py': b"VERSION = '2.2.1'\n",
                                        'ai_usage_tracker/updates/recovery.py': b'pass\n'})
        verification._stage(bytearray(self.archive), self.current)
        helper.seal(self.current)
        (root / 'current').symlink_to(self.current.relative_to(root))
        manage.replace(root / 'policy', keyless.POLICY)
        with locked(root) as store:
            store.record(self.change, Phase.INSTALLED)
        self.enterContext(patch.object(manage, 'ROOT', root))
        self.enterContext(patch.object(manage, 'TAG', self.change.new))
        self.package = self.enterContext(patch.object(manage, 'package', return_value=self.archive))
        self.ctl = self.enterContext(patch.object(manage, 'ctl', return_value='inactive'))
        self.enterContext(patch.object(helper.UserService, 'dependencies', return_value=True))
        self.enterContext(patch.object(keyless, 'dependencies'))

    def refresh(self) -> None:
        manage.manage('refresh-bootstrap', keyless=True)

    def guided_service(self):
        self.ctl.side_effect = lambda *args: '123' if 'MainPID' in args else 'inactive'
        self.enterContext(patch.object(guided, 'TAG', self.change.new))
        self.enterContext(patch.object(guided, 'ctl', return_value='inactive'))
        self.enterContext(patch.object(download, 'fetch', return_value=b'proof'))
        self.verify = self.enterContext(patch.object(keyless, 'verify'))
        self.stop = self.enterContext(patch.object(helper.UserService, 'stop'))
        return self.enterContext(patch.object(helper.UserService, 'start'))

    def test_rejected_proof_never_stops(self) -> None:
        self.guided_service()
        self.verify.side_effect = ValueError('wrong release')
        with self.assertRaises(ValueError):
            manage.refresh_bootstrap(pid='123')
        self.stop.assert_not_called()
        self.package.assert_not_called()
        self.assertFalse(recovery.supported(self.root))

    def test_changed_pid_cancels_before_stop(self) -> None:
        self.guided_service()
        with self.assertRaises(UnsafeLayout):
            manage.refresh_bootstrap(pid='456')
        self.stop.assert_not_called()
        self.assertFalse(recovery.supported(self.root))

    def test_wrong_health_reverses_exchange_and_restarts_original(self) -> None:
        start = self.guided_service()
        start.side_effect = [Health('v9.0.0', True), Health(self.change.new, True)]
        original = self.bootstrap.stat().st_ino
        with self.assertRaises(TimeoutError):
            manage.refresh_bootstrap(pid='123')
        self.assertEqual(self.bootstrap.stat().st_ino, original)
        self.assertEqual(start.call_count, 2)
        self.assertEqual(helper.before_start(self.root), self.current)

    def test_interruption_after_exchange_leaves_complete_bootstrap(self) -> None:
        start = self.guided_service()
        start.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            manage.refresh_bootstrap(pid='123')
        self.assertTrue(recovery.supported(self.root))
        self.assertEqual(helper.before_start(self.root), self.current)
        backup, = self.root.glob('bootstrap-previous-*')
        self.assertEqual((backup / 'ai_usage_tracker/updates/helper.py').read_bytes(), b'# original\n')
        with self.assertRaises(UnsafeLayout):
            manage.refresh_bootstrap(pid='123')

    def test_independent_copy_and_backup(self) -> None:
        self.assertFalse(recovery.supported(self.root))
        self.refresh()
        self.assertTrue(recovery.supported(self.root))
        self.assertEqual(helper.before_start(self.root), self.current)
        self.assertEqual(config.load_config()['appearance']['font_size'], 17)
        (self.current / 'ai_usage_tracker/updates/recovery.py').unlink()
        self.assertTrue(recovery.supported(self.root))
        backup, = self.root.glob('bootstrap-previous-*')
        self.assertEqual((backup / 'ai_usage_tracker/version.py').read_bytes(), b"VERSION = '2.2.0'\n")

    def test_mismatched_checkout_or_dirty_release(self) -> None:
        self.package.return_value = self.archive + b'x'
        with self.assertRaises(UnsafeLayout):
            self.refresh()
        self.package.return_value = self.archive
        (self.current / 'unexpected').touch()
        with self.assertRaises(UnsafeLayout):
            self.refresh()
        self.assertFalse(recovery.supported(self.root))

    def test_beta_cannot_supply_bootstrap(self) -> None:
        tag = 'v2.3.0-beta.1'
        with patch.object(manage, 'TAG', tag), self.assertRaises(ValueError):
            self.refresh()
        self.package.assert_not_called()

    def test_conflicting_trust(self) -> None:
        manage.replace(self.root / 'pin', b'p' * 32)
        with self.assertRaises(ValueError):
            self.refresh()
        self.assertFalse((self.bootstrap / 'ai_usage_tracker/updates/recovery.py').exists())

    def test_running_or_pending(self) -> None:
        self.ctl.return_value = 'active'
        with self.assertRaises(UnsafeLayout):
            self.refresh()
        self.ctl.return_value = 'inactive'
        with locked(self.root) as store:
            store.begin(self.change)
        with self.assertRaises(UnsafeLayout):
            self.refresh()
        self.assertFalse(recovery.supported(self.root))
