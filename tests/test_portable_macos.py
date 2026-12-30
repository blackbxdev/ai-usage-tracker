import plistlib
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ai_usage_tracker import config, macos, portable
from ai_usage_tracker.contracts import MenuLine, Snapshot, StripValue
from ai_usage_tracker.macos import icons
from ai_usage_tracker.macos.services import Login, load_key, notify, open_url, save_key
from ai_usage_tracker.notifications import Alert
from ai_usage_tracker.providers.openrouter import ACTIVITY, DASHBOARD


class ActivationTests(unittest.TestCase):
    def setUp(self) -> None:
        kit = Mock(NSApplicationActivationPolicyAccessory=1)
        self.app = kit.NSApplication.sharedApplication.return_value
        self.status_bar = kit.NSStatusBar.systemStatusBar
        foundation = Mock(NSObject=type('NSObject', (), {'new': Mock()}))
        with patch.dict(sys.modules, AppKit=kit, Foundation=foundation, objc=Mock()):
            self.create = runpy.run_module('ai_usage_tracker.macos.appkit')['StatusBar']

    def test_already_accessory(self) -> None:
        self.app.activationPolicy.return_value = 1
        self.app.setActivationPolicy_.return_value = False
        self.create()
        self.app.setActivationPolicy_.assert_not_called()
        self.status_bar.assert_called_once_with()

    def test_transition_to_accessory(self) -> None:
        self.app.activationPolicy.side_effect = [0, 1]
        self.app.setActivationPolicy_.return_value = True
        self.create()
        self.app.setActivationPolicy_.assert_called_once_with(1)
        self.assertEqual(self.app.activationPolicy.call_count, 2)
        self.status_bar.assert_called_once_with()

    def test_refused_transition(self) -> None:
        self.app.activationPolicy.return_value = 0
        self.app.setActivationPolicy_.return_value = False
        with self.assertRaises(portable.ServiceUnavailable):
            self.create()
        self.status_bar.assert_not_called()

    def test_wrong_final_policy(self) -> None:
        self.app.activationPolicy.side_effect = [0, 2]
        self.app.setActivationPolicy_.return_value = True
        with self.assertRaises(portable.ServiceUnavailable):
            self.create()
        self.status_bar.assert_not_called()


class ShellTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bar = Mock()
        self.callbacks = Mock()
        self.cfg = config.default_config()
        self.cfg['appearance']['show_icons'] = False
        self.views = {'codex': Snapshot(StripValue('!', 'Disconnected')),
                      'openrouter': Snapshot(StripValue('$12', 'Balance'),
                                             (MenuLine('Daily spend'),), (DASHBOARD, ACTIVITY))}
        self.shell = macos.Shell(self.bar, portable.Services(), macos.Actions(
            self.callbacks.refresh, self.callbacks.settings, self.callbacks.quit, self.callbacks.url))
        self.addCleanup(self.shell.close)

    def test_compact_keeps_groups_and_live_actions(self) -> None:
        self.shell.render(self.views, self.cfg, 'full')
        full = self.bar.show.call_args.args[0]
        self.assertEqual([item.value.text for item in full.strip], ['$12', '!'])
        self.shell.render(self.views, self.cfg, 'compact')
        compact = self.bar.show.call_args.args[0]
        self.assertEqual(len(compact.strip), 1)
        self.assertEqual(full.rows, compact.rows)
        self.assertIn('Daily spend', [row.title for row in compact.rows])
        for row in compact.rows:
            if row.action:
                row.action()
        self.assertEqual([c.args[0] for c in self.callbacks.url.call_args_list],
                         [DASHBOARD.url, ACTIVITY.url])
        self.callbacks.refresh.assert_called_once_with()
        self.callbacks.settings.assert_called_once_with()
        self.callbacks.quit.assert_called_once_with()

    def test_empty_and_close(self) -> None:
        self.shell.render({}, self.cfg, 'full')
        frame = self.bar.show.call_args.args[0]
        self.assertEqual([r.key for r in frame.rows if r.key], ['r', ',', 'q'])
        self.shell.close()
        self.shell.close()
        self.shell.render(self.views, self.cfg, 'full')
        self.bar.show.assert_called_once()
        self.bar.close.assert_called_once()

    def test_reorder_and_changed_reading(self) -> None:
        self.shell.render(self.views, self.cfg, 'compact')
        self.cfg['appearance']['order'].reverse()
        self.views['codex'] = Snapshot(StripValue('64%', 'Weekly'))
        self.shell.render(self.views, self.cfg, 'full')
        self.assertEqual(self.bar.show.call_args.args[0].strip[0].value.text, '64%')


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.login = Login(Path(home.name), ('/Applications/Test App',))

    def test_next_login_only(self) -> None:
        self.login(False)
        self.assertFalse(self.login.path.parent.exists())
        self.login(True)
        first = self.login.path.stat().st_ino
        self.login(True)
        self.assertEqual(first, self.login.path.stat().st_ino)
        job = plistlib.loads(self.login.path.read_bytes())
        self.assertEqual(job['ProgramArguments'], ['/Applications/Test App'])
        self.assertTrue(job['RunAtLoad'])
        self.login(False)
        self.login(False)
        self.assertFalse(self.login.path.exists())

    def test_foreign_file_preserved(self) -> None:
        self.login.path.parent.mkdir(parents=True)
        self.login.path.write_bytes(b'unrelated')
        for enabled in (True, False):
            with self.assertRaises(OSError):
                self.login(enabled)
        self.assertEqual(self.login.path.read_bytes(), b'unrelated')

    def test_failed_publish_cleans_temporary_file(self) -> None:
        with patch('os.link', side_effect=OSError), self.assertRaises(OSError):
            self.login(True)
        self.assertEqual(list(self.login.path.parent.iterdir()), [])

    def test_selected_icon_and_oversize_fallback(self) -> None:
        selected = self.login.home / 'custom.png'
        custom = (icons.ROOT / 'quota.png').read_bytes()
        selected.write_bytes(custom)
        with patch.object(icons, 'config_dir', return_value=self.login.home):
            self.assertEqual(next(icons.candidates('claude', str(selected))), custom)
            selected.write_bytes(custom + bytes(icons.LIMIT))
            self.assertEqual(next(icons.candidates('claude', str(selected))),
                             (icons.ROOT / 'claude.png').read_bytes())

    def test_workspace_failure_and_foreign_url(self) -> None:
        kit = Mock()
        workspace = kit.NSWorkspace.sharedWorkspace.return_value
        workspace.openURL_.return_value = False
        with patch.dict('sys.modules', AppKit=kit, Foundation=Mock()):
            for url in ('file:///fixture', DASHBOARD.url):
                with self.assertRaises(portable.ServiceUnavailable):
                    open_url(url)
        workspace.openURL_.assert_called_once()

    def test_notification_requires_authorization(self) -> None:
        api, foundation = Mock(), Mock()
        foundation.NSBundle.mainBundle.return_value.bundlePath.return_value = '/Test.app'
        center = api.UNUserNotificationCenter.currentNotificationCenter.return_value
        with patch.dict('sys.modules', UserNotifications=api, Foundation=foundation):
            notify(Alert('Fixture', 'Synthetic usage'))
            callback = center.requestAuthorizationWithOptions_completionHandler_.call_args.args[1]
            callback(False, None)
            center.addNotificationRequest_withCompletionHandler_.assert_not_called()
            callback(True, None)
            center.addNotificationRequest_withCompletionHandler_.assert_called_once()

    def test_runtime_rolls_back_on_save_failure(self) -> None:
        with patch.object(config, 'load_config', config.default_config), \
                patch.object(portable, 'config_path', return_value=self.login.path), \
                patch.object(portable, 'Analytics', Mock()), \
                patch.object(portable, 'Readings', Mock()), \
                patch.object(config, 'save_config', side_effect=OSError):
            runtime = portable.Runtime(Mock(), portable.Services(set_login=self.login), adapters=[])
            draft = runtime.current
            draft['general']['launch_on_login'] = True
            with self.assertRaises(OSError):
                runtime.apply(draft)
            self.assertFalse(self.login.path.exists())
            self.assertFalse(runtime.current['general']['launch_on_login'])

    def test_keychain_update_and_failure(self) -> None:
        api = Mock(errSecItemNotFound=-1)
        api.SecItemUpdate.side_effect = [-1, 0, -2]
        api.SecItemAdd.return_value = (0, None)
        api.SecItemCopyMatching.side_effect = [(0, b'fixture'), (-2, None)]
        with patch.dict('sys.modules', Security=api):
            save_key('fixture')
            save_key('replacement')
            api.SecItemAdd.assert_called_once()
            self.assertEqual(load_key(), 'fixture')
            with self.assertRaises(portable.ServiceUnavailable):
                load_key()
            with self.assertRaises(portable.ServiceUnavailable) as failure:
                save_key('replacement')
            self.assertNotIn('replacement', str(failure.exception))
