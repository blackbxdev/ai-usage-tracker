import os
import sys
import unittest
from unittest.mock import MagicMock, patch

from ai_usage_tracker import config, portable
from ai_usage_tracker.contracts import MenuLine, Snapshot, StripValue
from ai_usage_tracker.notifications import Alert
from ai_usage_tracker.providers.openrouter import ACTIVITY, DASHBOARD, activity_url
from ai_usage_tracker.windows import Shell, services


class WindowsTray(unittest.TestCase):
    def setUp(self):
        self.config = config.default_config()
        self.config['providers']['codex']['enabled'] = True
        self.config['providers']['openrouter']['enabled'] = True
        self.views = {
            'codex': Snapshot(StripValue('5.00% · 13 cr', 'Weekly'), (MenuLine('Reset Friday'),)),
            'openrouter': Snapshot(StripValue('$42.75', 'Balance', True), links=(ACTIVITY, DASHBOARD)),
            'claude': Snapshot(StripValue('!', 'Unavailable')),
        }
        self.backend = MagicMock()
        self.created: list[MagicMock] = []

        def create() -> MagicMock:
            icon = MagicMock()
            self.created.append(icon)
            return icon

        self.backend.create.side_effect = create
        self.shell = Shell(self.backend)
        self.addCleanup(self.shell.close)

    def render(self, mode='providers'):
        self.shell.render(self.views, self.config, mode)
        return self.backend.menu.call_args.args[0]

    def test_grouped_order_precision_and_severity(self):
        groups = self.render('single')
        self.assertEqual([g.key for g in groups], ['openrouter', 'codex'])
        self.assertEqual([g.level for g in groups], [1, 2])
        self.assertEqual(groups[0].links, (ACTIVITY, DASHBOARD))
        self.assertEqual(groups[1].lines, ('Reset Friday',))
        badge = self.created[0].update.call_args.args[0]
        self.assertIn('5.00% · 13 cr', badge.tip)
        self.assertIn('$42.75', badge.tip)
        self.assertEqual(badge.primary.key, 'codex')

    def test_mode_changes_retire_obsolete_handles(self):
        self.render()
        before = self.created.copy()
        self.render()
        self.assertEqual(self.backend.create.call_count, 2)
        self.render('single')
        for icon in before:
            icon.close.assert_called_once()
        self.assertEqual(list(self.shell.icons), ['single'])

    def test_empty_keeps_settings_access(self):
        self.views.clear()
        self.assertEqual(self.render(), ())
        self.assertEqual(list(self.shell.icons), ['single'])

    def test_appearance_and_failure(self):
        self.config['appearance']['icon_paths']['codex'] = 'chosen.png'
        self.config['appearance']['highlight_burn'] = False
        self.config['providers']['claude']['enabled'] = True
        router, codex, claude = self.render()
        self.assertEqual(router.level, 0)
        self.assertEqual(codex.path, 'chosen.png')
        self.assertIn('Unavailable', claude.title)
        self.assertEqual(claude.level, 2)

    def test_partial_creation_failure_releases_new_handles(self):
        first = MagicMock()
        self.backend.create.side_effect = [first, OSError()]
        with self.assertRaises(OSError):
            self.render()
        first.close.assert_called_once()
        self.assertFalse(self.shell.icons)

    def test_second_update_failure_restores_both_badges_then_retries(self):
        self.render()
        router, codex = self.created
        before = [icon.update.call_args.args[0] for icon in self.created]
        self.views['openrouter'] = Snapshot(StripValue('$99', 'Balance'))
        self.views['codex'] = Snapshot(StripValue('77%', 'Weekly'))
        codex.update.side_effect = [RuntimeError('display'), None, None]
        with self.assertRaisesRegex(RuntimeError, 'display'):
            self.render()
        self.assertEqual([icon.update.call_args.args[0] for icon in self.created], before)
        self.backend.menu.assert_called_once()
        self.render()
        self.assertIn('$99', router.update.call_args.args[0].tip)
        self.assertIn('77%', codex.update.call_args.args[0].tip)

    def test_cleanup_continues_after_error(self):
        self.render()
        router, codex = self.created
        codex.close.side_effect = OSError()
        with self.assertRaises(OSError):
            self.shell.close()
        router.close.assert_called_once()
        self.backend.close.assert_called_once()

    def test_disabling_provider_retires_even_if_snapshot_remains(self):
        self.render()
        self.config['providers']['codex']['enabled'] = False
        self.render()
        self.assertEqual(list(self.shell.icons), ['openrouter'])

    def test_alert_and_late_render_after_close(self):
        self.render()
        icon = self.created[0]
        alert = Alert('Sample', 'Low', True)
        self.shell.services.notify(alert)
        icon.notify.assert_called_once_with(alert)
        self.shell.close()
        self.shell.close()
        self.shell.render({}, self.config, 'single')
        self.backend.close.assert_called_once()
        self.assertFalse(self.shell.icons)
        with self.assertRaises(portable.ServiceUnavailable):
            self.shell.services.notify(alert)


class WindowsServices(unittest.TestCase):
    def test_login_idempotent_and_reversible(self):
        reg = MagicMock(REG_SZ=1)
        values = {}

        def query(key, name):
            if name not in values:
                raise FileNotFoundError
            return values[name], 1

        reg.QueryValueEx.side_effect = query
        reg.SetValueEx.side_effect = lambda _, name, reserved, kind, data: values.update({name: data})
        reg.DeleteValue.side_effect = lambda _, name: values.pop(name)
        with patch.dict(sys.modules, winreg=reg), patch.object(sys, 'frozen', True, create=True), \
                patch.object(sys, 'executable', r'C:\Test App\tracker.exe'):
            for enabled in (False, True, True, False, False):
                services.set_login(enabled)
            self.assertEqual(values, {})
            reg.DeleteValue.assert_called_once()
            self.assertEqual(reg.SetValueEx.call_count, 1)
            self.assertEqual(reg.SetValueEx.call_args.args[-1], '"C:\\Test App\\tracker.exe"')
            runtime = portable.Runtime.__new__(portable.Runtime)
            runtime.closed = False
            runtime.services = portable.Services(set_login=services.set_login)
            runtime._current = config.default_config()
            draft = runtime.current
            draft['general']['launch_on_login'] = True
            with patch.object(config, 'save_config', side_effect=OSError('disk full')):
                with self.assertRaisesRegex(OSError, 'disk full'):
                    runtime.apply(draft)
            self.assertEqual(values, {})
            reg.DeleteValue.reset_mock()
            reg.QueryValueEx.side_effect = None
            reg.QueryValueEx.return_value = ('foreign', 1)
            with self.assertRaises(portable.ServiceUnavailable):
                services.set_login(True)
            services.set_login(False)
            reg.DeleteValue.assert_not_called()

    def test_vault_roundtrip_and_redacted_failure(self):
        vault = MagicMock(error=OSError)
        with patch.dict(sys.modules, win32cred=vault, pywintypes=vault):
            services.save_key('synthetic')
            vault.CredRead.return_value = vault.CredWrite.call_args.args[0]
            self.assertEqual(services.load_key(), 'synthetic')
            vault.CredRead.side_effect = OSError('synthetic')
            with self.assertRaises(portable.ServiceUnavailable) as caught:
                services.load_key()
            self.assertNotIn('synthetic', str(caught.exception))

    def test_os_url_dispatch(self):
        with patch.object(os, 'startfile', create=True) as launch:
            for url in (DASHBOARD.url, activity_url()):
                services.open_url(url)
                launch.assert_called_with(url)
            with self.assertRaises(portable.ServiceUnavailable):
                services.open_url('https://openrouter.ai.example.org/')
            self.assertEqual(launch.call_count, 2)
