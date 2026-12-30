import errno
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ai_usage_tracker import config, portable
from ai_usage_tracker.macos import login
from ai_usage_tracker.macos.services import Login, desktop_services


class LoginChanges(unittest.TestCase):
    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.old = Login(self.home, ('/Applications/Old.app/Contents/MacOS/Tracker',))
        self.new = Login(self.home, ('/Applications/New.app/Contents/MacOS/Tracker',))
        self.path = self.new.path
        with patch.object(Path, 'home', return_value=self.home), \
                patch.object(sys, 'frozen', True, create=True), \
                patch.object(sys, 'executable', self.new.command[0]):
            self.services = desktop_services()

    def failed_save(self, enabled: bool) -> None:
        current = config.default_config()
        current['general']['launch_on_login'] = not enabled
        with patch.object(config, 'load_config', return_value=current), \
                patch.object(portable, 'config_path', return_value=self.home / 'settings'), \
                patch.object(portable, 'Analytics'), patch.object(portable, 'Readings'), \
                patch.object(config, 'save_config', side_effect=OSError('save failed')):
            runtime = portable.Runtime(Mock(), self.services, adapters=[])
            draft = runtime.current
            draft['general']['launch_on_login'] = enabled
            with self.assertRaisesRegex(OSError, 'save failed'):
                runtime.apply(draft)
            self.assertEqual(runtime.current, current)

    def test_missing_despite_enabled_config(self) -> None:
        self.failed_save(False)
        self.assertFalse(self.path.exists())

    def test_disable_rollback_when_file_creation_stays_unavailable(self) -> None:
        self.new(True)
        original = self.path.stat()
        data = self.path.read_bytes()
        with patch.object(login, 'NamedTemporaryFile', side_effect=OSError(errno.ENOSPC, 'quota')) as create:
            self.failed_save(False)
        create.assert_not_called()
        self.assertEqual(self.path.stat().st_ino, original.st_ino)
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_relocation_rollback_reuses_original_and_finishes_once(self) -> None:
        self.old(True)
        original = self.path.stat()
        change = self.new.change(True)
        with patch.object(login, 'NamedTemporaryFile', side_effect=OSError(errno.ENOSPC, 'quota')):
            change()
            change()
            change.commit()
        self.assertEqual(self.path.stat().st_ino, original.st_ino)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_runtime_commit_discards_original_only_after_save(self) -> None:
        self.new(True)
        original = self.path.stat()
        current = config.default_config()
        current['general']['launch_on_login'] = True

        def save(draft: config.Config) -> None:
            self.assertFalse(draft['general']['launch_on_login'])
            self.assertFalse(self.path.exists())
            self.assertEqual([p.stat().st_ino for p in self.path.parent.iterdir()], [original.st_ino])

        with patch.object(config, 'load_config', return_value=current), \
                patch.object(portable, 'config_path', return_value=self.home / 'settings'), \
                patch.object(portable, 'Analytics'), patch.object(portable, 'Readings'), \
                patch.object(config, 'save_config', side_effect=save):
            runtime = portable.Runtime(Mock(), self.services, adapters=[])
            draft = runtime.current
            draft['general']['launch_on_login'] = False
            runtime.apply(draft)
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_direct_setter_commits_and_cleans_up(self) -> None:
        self.old(True)
        self.services.set_login(True)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.services.set_login(False)
        self.services.set_login(False)
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_commit_cannot_be_undone(self) -> None:
        self.new(True)
        change = self.new.change(False)
        change.commit()
        change.commit()
        change()
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_plain_callable_undo_remains_supported(self) -> None:
        undo = Mock(spec=lambda: None)
        change = Mock(return_value=undo)
        self.services = portable.Services(change_login=change)
        self.failed_save(True)
        change.assert_called_once_with(True)
        undo.assert_called_once_with()

    def test_present_despite_disabled_config(self) -> None:
        self.new(True)
        before = self.path.stat()
        self.failed_save(True)
        self.assertEqual(self.path.stat().st_ino, before.st_ino)

    def test_disable_after_move(self) -> None:
        self.old(True)
        self.new(False)
        self.assertFalse(self.path.exists())

    def test_retarget_after_move(self) -> None:
        self.old(True)
        self.new(True)
        self.assertEqual(plistlib.loads(self.path.read_bytes())['ProgramArguments'], list(self.new.command))

    def test_failed_save_restores_moved_job(self) -> None:
        self.old(True)
        original = self.path.read_bytes()
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                self.failed_save(enabled)
                self.assertEqual(self.path.read_bytes(), original)

    def test_failed_retarget_preserves_job(self) -> None:
        self.old(True)
        original = self.path.read_bytes()
        with patch('os.link', side_effect=OSError('publish failed')), self.assertRaises(OSError):
            self.new.change(True)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_failed_save_removes_only_new_job(self) -> None:
        self.failed_save(True)
        self.assertFalse(self.path.exists())

    def test_unknown_job_with_same_label(self) -> None:
        self.old(True)
        job = plistlib.loads(self.path.read_bytes())
        for extra in ({'KeepAlive': True}, {'ProgramArguments': ['/bin/other']}):
            unknown = plistlib.dumps(job | extra)
            self.path.write_bytes(unknown)
            for enabled in (True, False):
                with self.assertRaises(portable.ServiceUnavailable):
                    self.new.change(enabled)
                self.assertEqual(self.path.read_bytes(), unknown)

    def test_undo_ignores_identical_replacement(self) -> None:
        undo = self.new.change(True)
        replacement = self.home / 'replacement'
        replacement.write_bytes(self.path.read_bytes())
        replacement.replace(self.path)
        undo()
        self.assertTrue(self.path.exists())

    def test_undo_leaves_new_owners_file(self) -> None:
        self.old(True)
        for enabled in (False, True):
            undo = self.new.change(enabled)
            self.path.write_bytes(b'new owner')
            undo()
            self.assertEqual(self.path.read_bytes(), b'new owner')
            self.assertEqual(list(self.path.parent.iterdir()), [self.path])
            self.path.unlink()
            self.old(True)

    def test_failed_adapter_does_not_call_legacy_setter(self) -> None:
        setter = Mock()
        change = Mock(side_effect=OSError('adapter failed'))
        services = portable.Services(set_login=setter, change_login=change)
        with patch.object(config, 'load_config', config.default_config), \
                patch.object(portable, 'config_path', return_value=self.home / 'settings'), \
                patch.object(portable, 'Analytics'), patch.object(portable, 'Readings'), \
                patch.object(config, 'save_config') as save:
            runtime = portable.Runtime(Mock(), services, adapters=[])
            draft = runtime.current
            draft['general']['launch_on_login'] = True
            with self.assertRaisesRegex(OSError, 'adapter failed'):
                runtime.apply(draft)
            change.assert_called_once_with(True)
            save.assert_not_called()
            setter.assert_not_called()
