import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from ai_usage_tracker import config, migration, paths
from ai_usage_tracker.providers.openrouter import OpenRouterProvider
from ai_usage_tracker.readings import Readings


@skipUnless(os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') == '1', 'Requires isolated Xvfb')
class UsageImportTests(TestCase):
    def setUp(self) -> None:
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=root, XDG_STATE_HOME=root + '/state',
                                     XDG_CONFIG_HOME=root + '/config', XDG_CACHE_HOME=root + '/cache'))
        from ai_usage_tracker.desktop import Desktop, Gtk
        self.ok = Gtk.ResponseType.OK
        self.cancel = Gtk.ResponseType.CANCEL
        self.app = Desktop(backend=Mock(), deliver=Mock())
        self.addCleanup(self.app.window.destroy)
        self.submit = self.enterContext(patch.object(self.app.pool, 'submit'))
        self.import_usage = self.enterContext(patch.object(migration, 'migrate_usage', wraps=migration.migrate_usage))
        self.source = Path(root) / '.local/state/openrouter-lens'
        config.write_document(Path(root) / '.config/openrouter-lens/config.json',
                              {'stale_after_failures': 7}, replace=False)
        with patch('ai_usage_tracker.providers.openrouter._read', side_effect=[
                {'total_usage': '19', 'total_credits': '80'}, {'usage': '8'}]):
            provider = OpenRouterProvider(lambda _: 'fixture', clock=lambda: 1704110460)
            self.sample = provider.poll({'enabled': True, 'credential_source': 'environment'})
        config.write_document(self.source / 'daily.json', {'baseline': '10', 'started': 1704110400}, replace=False)
        periods: config.Document = {'id': self.sample.usage.key_id, 'last': '6'}
        for name, total in [('today', '5'), ('week', '4'), ('month', '3')]:
            periods[name] = {'at': 1704110400, 'total': total}
        config.write_document(self.source / 'key-periods.json', periods, replace=False)

    def test_onboarding_save_uses_imported_baselines_on_first_poll(self) -> None:
        dialog = self.app._onboard()
        dialog.migrate_button.clicked()
        self.import_usage.assert_not_called()
        dialog.opt_ins['openrouter'].set_active(True)
        dialog.response(self.ok)
        self.assertEqual(config.load_config()['advanced']['stale_after_failures'], 7)
        with patch.object(self.app.router, 'poll', return_value=self.sample), patch('ai_usage_tracker.app.GLib.idle_add') as post:
            self.submit.call_args.args[0]()
            finish, sample = post.call_args.args
            finish(sample)
        lines = [line.text for line in self.app.scheduler.views()['openrouter'].menu]
        self.assertTrue(any(line.startswith('Today (') and '$9.00' in line for line in lines))
        self.assertTrue(any('today $3.00' in line and 'week $4.00' in line and 'month $5.00' in line
                            for line in lines))
        self.import_usage.assert_called_once_with(opt_in=True)
        self.assertEqual(config.read_document(self.source / 'key-periods.json')['last'], '6')

    def test_settings_preserves_existing_daily_and_reloads_only_imported_periods(self) -> None:
        existing = {'baseline': '12', 'started': 1704110400}
        config.write_document(paths.state_dir() / 'daily.json', existing, replace=False)
        readings = self.app.readings = Readings(Mock())
        readings.totals.records['key-periods.json'] = {}
        dialog = self.app.settings()
        dialog.migrate_button.clicked()
        dialog.opt_ins['openrouter'].set_active(True)
        dialog.response(self.ok)
        self.assertEqual(config.read_document(paths.state_dir() / 'daily.json'), existing)
        lines = [line.text for line in self.app._accept(self.sample).menu]
        self.assertTrue(any('week $4.00' in line for line in lines))
        self.assertIs(self.app.readings, readings)
        self.app.settings().response(self.ok)
        self.import_usage.assert_called_once_with(opt_in=True)

    def test_cancel_then_ordinary_save_does_not_inherit_consent(self) -> None:
        dialog = self.app.settings()
        dialog.migrate_button.clicked()
        dialog.response(self.cancel)
        self.app.settings().response(self.ok)
        self.assertTrue(paths.config_path().exists())
        self.import_usage.assert_not_called()
        self.assertFalse(paths.state_dir().exists())

    def test_failed_save_does_not_import(self) -> None:
        dialog = self.app.settings()
        dialog.migrate_button.clicked()
        with patch.object(config, 'save_config', side_effect=PermissionError):
            dialog.response(self.ok)
        self.assertTrue(dialog.error.get_text())
        self.import_usage.assert_not_called()
        self.assertFalse(paths.state_dir().exists())
        dialog.response(self.cancel)

    def test_failed_draft_import_does_not_authorize_usage_on_save(self) -> None:
        dialog = self.app.settings()
        with patch.object(migration, 'migrate_settings', side_effect=config.ConfigError('Invalid draft')):
            dialog.migrate_button.clicked()
        self.assertTrue(dialog.error.get_text())
        dialog.response(self.ok)
        self.assertTrue(paths.config_path().exists())
        self.import_usage.assert_not_called()
        self.assertFalse(paths.state_dir().exists())

    def test_demo_save_never_migrates(self) -> None:
        from ai_usage_tracker.app import Runtime
        demo = Runtime(demo=True)
        self.addCleanup(demo.window.destroy)
        with patch.object(demo.pool, 'submit'), patch.object(migration, 'migrate_settings') as draft:
            dialog = demo.settings()
            self.assertFalse(dialog.migrate_button.get_visible())
            dialog.response(self.ok)
            draft.assert_not_called()
        self.import_usage.assert_not_called()
        self.assertFalse(paths.state_dir().exists())
