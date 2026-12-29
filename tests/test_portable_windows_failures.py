import sys
import unittest
from importlib import import_module
from unittest.mock import MagicMock, patch

from ai_usage_tracker import config, portable
from ai_usage_tracker.contracts import Snapshot, StripValue
from ai_usage_tracker.providers.openrouter import ACTIVITY, DASHBOARD
from ai_usage_tracker.windows import Badge, Shell, group, services


class LoginRollback(unittest.TestCase):
    def setUp(self):
        self.reg = MagicMock(REG_SZ=1)
        self.enterContext(patch.dict(sys.modules, winreg=self.reg))
        self.enterContext(patch.object(sys, 'frozen', True, create=True))
        self.enterContext(patch.object(sys, 'executable', r'C:\demo.exe'))
        self.values = {'other': ('untouched', 1)}
        self.owned = ('"C:\\demo.exe"', 1)

        def query(key, name):
            if name not in self.values:
                raise FileNotFoundError
            return self.values[name]

        self.reg.QueryValueEx.side_effect = query
        self.reg.SetValueEx.side_effect = lambda k, n, r, t, v: self.values.update({n: (v, t)})
        self.reg.DeleteValue.side_effect = lambda k, n: self.values.pop(n)
        shell = Shell(MagicMock())
        self.addCleanup(shell.close)
        self.runtime = portable.Runtime.__new__(portable.Runtime)
        self.runtime.closed = False
        self.runtime.services = shell.services
        self.runtime._current = config.default_config()

    def failed_save(self, enabled):
        self.runtime._current['general']['launch_on_login'] = not enabled
        draft = self.runtime.current
        draft['general']['launch_on_login'] = enabled
        before = self.values.copy()
        with patch.object(config, 'save_config', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(OSError, 'disk full'):
                self.runtime.apply(draft)
        self.assertEqual(self.values, before)

    def test_missing_when_disabling(self):
        self.failed_save(False)
        self.reg.SetValueEx.assert_not_called()

    def test_present_when_enabling(self):
        self.values[services.NAME] = self.owned
        self.failed_save(True)
        self.reg.DeleteValue.assert_not_called()

    def test_real_changes_undo_in_each_direction(self):
        self.failed_save(True)
        self.values[services.NAME] = self.owned
        self.failed_save(False)
        self.assertEqual(self.reg.SetValueEx.call_count, 2)
        self.assertEqual(self.reg.DeleteValue.call_count, 2)

    def test_failed_registry_change_does_not_attempt_inverse(self):
        self.reg.SetValueEx.side_effect = PermissionError('denied')
        draft = self.runtime.current
        draft['general']['launch_on_login'] = True
        with patch.object(config, 'save_config') as save, self.assertRaises(PermissionError):
            self.runtime.apply(draft)
        save.assert_not_called()
        self.reg.QueryValueEx.assert_called_once()
        self.assertNotIn(services.NAME, self.values)

    def test_undo_preserves_intervening_foreign_value(self):
        change = self.runtime.services.change_login
        if change is None:
            self.fail('Missing Windows login transaction')
        for enabled in (True, False):
            if enabled:
                self.values.pop(services.NAME, None)
            else:
                self.values[services.NAME] = self.owned
            undo = change(enabled)
            self.values[services.NAME] = ('foreign', 2)
            undo()
            self.assertEqual(self.values[services.NAME], ('foreign', 2))


class TrayRecovery(unittest.TestCase):
    def setUp(self):
        modules = {name: MagicMock() for name in ('PySide6', 'PySide6.QtCore', 'PySide6.QtGui',
                                                  'PySide6.QtWidgets')}
        self.enterContext(patch.dict(sys.modules, modules))
        self.enterContext(patch.dict(sys.modules['ai_usage_tracker.windows'].__dict__))
        self.tray = import_module('ai_usage_tracker.windows.tray')
        self.art = self.enterContext(patch.object(self.tray, 'artwork'))

    def test_partial_native_update_does_not_cache_old_badge(self):
        self.tray.QApplication.palette().window().color().lightness.return_value = 200
        icon = self.tray.TrayIcon(MagicMock())
        self.addCleanup(icon.close)
        previous, replacement = Badge(None, 'old'), Badge(None, 'new')
        with patch.object(self.tray, 'draw', side_effect=['old', 'new', 'old', 'new']):
            icon.update(previous)
            icon.tray.setToolTip.side_effect = [RuntimeError('tooltip'), None, None]
            with self.assertRaisesRegex(RuntimeError, 'tooltip'):
                icon.update(replacement)
            icon.update(previous)
            icon.tray.setIcon.assert_called_with('old')
            icon.update(replacement)
            icon.tray.setIcon.assert_called_with('new')

    def test_artwork_failure_keeps_working_actions_and_allows_reorder_retry(self):
        actions = tuple((name, MagicMock()) for name in ('Refresh', 'Settings', 'Quit'))
        opened = []
        backend = self.tray.Tray(actions, opened.append)
        live = {}

        def add(label):
            action = MagicMock()
            live[label] = action
            return action

        backend.popup.addAction.side_effect = add
        backend.popup.clear.side_effect = live.clear
        prefs = config.default_config()
        groups = (group('openrouter', Snapshot(StripValue('$42', ''), links=(ACTIVITY, DASHBOARD)), prefs),
                  group('codex', Snapshot(StripValue('73%', '')), prefs))
        backend.menu(groups)
        original = tuple(live)
        self.art.side_effect = [MagicMock(), RuntimeError('artwork')]
        with self.assertRaisesRegex(RuntimeError, 'artwork'):
            backend.menu(groups[::-1])
        self.art.side_effect = None
        backend.menu(groups)
        self.assertEqual(tuple(live), original)
        for label, callback in actions:
            live[label].triggered.connect.call_args.args[0]()
            callback.assert_called_once_with()
        for link in (ACTIVITY, DASHBOARD):
            live[link.label].triggered.connect.call_args.args[0](False)
        self.assertEqual(opened, [ACTIVITY.url, DASHBOARD.url])
        backend.menu(groups[::-1])
        self.assertEqual(next(iter(live)), groups[1].title)
