"""Run with AI_USAGE_TRACKER_TEST_XVFB=1 under isolated xvfb-run only."""
import os
import unittest

if os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') != '1':
    raise unittest.SkipTest('requires isolated Xvfb')

from ai_usage_tracker.contracts import StripValue
from ai_usage_tracker.ui import OnboardingDialog, SettingsDialog
from ai_usage_tracker.ui.strip import StripRenderer
from gi.repository import GLib, Gtk


def fixture() -> dict:
    return {
        'version': 1,
        'general': dict(timezone='system', time_format='system', launch_on_login=False,
                        show_disconnected=False),
        'appearance': dict(font_size=12, icon_size=16, icon_gap=5, provider_gap=12,
                           icon_paths={'openrouter': None, 'codex': None, 'claude': None},
                           show_icons=True, order=['openrouter', 'codex', 'claude'], highlight_burn=True),
        'notifications': dict(enabled=True, recovery=True),
        'updates': dict(automatic=True, notify=True, interval_hours=24, channel='stable', beta_hours=1),
        'advanced': dict(stale_after_failures=3),
        'providers': {
            'claude': dict(enabled=False, refresh_seconds=15, alerts_enabled=False,
                           metric='session', warning_percent=20, decimals=0),
            'openrouter': dict(enabled=False, credential_source='environment', workspace_id=None,
                               refresh_seconds=30, alerts_enabled=True, cooldown_seconds=300,
                               rolling_window_seconds=300, baseline_gap_seconds=90,
                               decimals=2, burn_alert_per_minute='1.00'),
            'codex': dict(enabled=False, credential_source='cli', refresh_seconds=600,
                          alerts_enabled=True, cooldown_seconds=3600, metric='weekly',
                          decimals=0, warning_percent=20, critical_percent=5,
                          show_credits=False, show_models=False),
        },
    }


class DialogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.current = fixture()
        self.saved = []

    def settings(self):
        dialog = SettingsDialog(self.current, self.saved.append)
        self.addCleanup(dialog.destroy)
        dialog.show_all()
        return dialog

    def test_settings_buttons_clear_window_edges(self) -> None:
        dialog = self.settings()
        for response in (Gtk.ResponseType.CANCEL, Gtk.ResponseType.OK):
            button = dialog.get_widget_for_response(response)
            x, y = button.translate_coordinates(dialog, 0, 0)
            self.assertGreaterEqual(dialog.get_allocated_width() - x - button.get_allocated_width(), 16)
            self.assertGreaterEqual(dialog.get_allocated_height() - y - button.get_allocated_height(), 16)

    def test_credits_preview_and_save(self) -> None:
        self.current['providers']['codex'].update(enabled=True, metric='session')
        dialog = self.settings()
        credits = dialog.fields['codex.show_credits']
        for active, text in ((True, '38% · 13 cr'), (False, '38%')):
            with self.subTest(active=active):
                credits.set_active(active)
                expected = StripRenderer().render({'codex': StripValue(text, '')}, self.current['appearance'])
                self.assertEqual(dialog.preview.get_pixbuf().get_pixels(), expected.tobytes())
        self.assertIn('available credits in the panel and menu', credits.get_tooltip_text())
        self.assertIn('Banked resets appear only in the menu', credits.get_tooltip_text())
        credits.set_active(True)
        dialog.response(Gtk.ResponseType.OK)
        self.assertTrue(self.saved[0]['providers']['codex']['show_credits'])

    def test_validation_returns_to_provider_in_navigation(self) -> None:
        dialog = self.settings()
        dialog.fields['codex.critical_percent'].set_text('25')
        dialog.stack.set_visible_child_name('about')
        dialog.response(Gtk.ResponseType.OK)
        self.assertEqual(dialog.navigation.get_selected_row().get_accessible().get_name(), 'Providers')
        self.assertEqual(dialog.tabs.get_current_page(), 1)
        self.assertEqual(dialog.get_focus(), dialog.fields['codex.critical_percent'])

    def test_save_roundtrip(self) -> None:
        del self.current['updates']
        self.current['providers']['codex']['unknown'] = 'not a setting'
        dialog = self.settings()
        dialog.get_widget_for_response(Gtk.ResponseType.OK).clicked()
        self.assertEqual(self.saved, [fixture()])

    def test_preview_and_cancel(self) -> None:
        dialog = self.settings()
        self.assertEqual(len(dialog.stack.get_children()), 6)
        self.assertTrue(all(w.get_tooltip_text() for w in dialog.fields.values()))
        before = dialog.preview.get_pixbuf()
        self.assertEqual(before.get_height(), 22)
        dialog.fields['appearance.show_icons'].set_active(False)
        self.assertEqual(dialog.preview.get_pixbuf().get_width(), before.get_width() - 42)
        dialog.response(Gtk.ResponseType.CANCEL)
        self.assertEqual(self.saved, [])
        self.assertEqual(self.current, fixture())

    def test_login_change_preserves_large_appearance_sizes(self) -> None:
        for key, size in [('font_size', 24), ('icon_size', 24), ('font_size', 128), ('icon_size', 256)]:
            with self.subTest(key=key, size=size):
                self.current = fixture()
                self.current['appearance'][key] = size
                dialog = self.settings()
                dialog.fields['general.launch_on_login'].set_active(True)
                preview = dialog.preview.get_pixbuf()
                dialog.response(Gtk.ResponseType.OK)
                self.assertEqual(len(self.saved), 1, dialog.error.get_text())
                expected = fixture()
                expected['appearance'][key] = size
                expected['general']['launch_on_login'] = True
                self.assertEqual(self.saved.pop(), expected)
                self.assertEqual(preview.get_height(), 22)

    def test_invalid_edits_block_save(self) -> None:
        dialog = self.settings()
        for key, text in [('general.timezone', '../bad'), ('codex.critical_percent', '20'),
                          ('openrouter.burn_alert_per_minute', 'NaN'),
                          ('openrouter.refresh_seconds', '0'), ('appearance.font_size', '129'),
                          ('appearance.icon_size', '257')]:
            with self.subTest(key=key):
                entry = dialog.fields[key]
                original = entry.get_text()
                entry.set_text(text)
                dialog.response(Gtk.ResponseType.OK)
                self.assertTrue(dialog.get_visible())
                self.assertTrue(dialog.error.get_text())
                self.assertFalse(self.saved)
                entry.set_text(original)

    def test_nested_save(self) -> None:
        dialog = self.settings()
        dialog.fields['openrouter.enabled'].set_active(True)
        dialog.fields['openrouter.burn_alert_per_minute'].set_text('0.25')
        dialog.fields['appearance.order'].set_active(1)
        dialog.response(Gtk.ResponseType.OK)
        expected = fixture()
        expected['providers']['openrouter'].update(enabled=True, burn_alert_per_minute='0.25')
        expected['appearance']['order'] = ['codex', 'openrouter', 'claude']
        self.assertEqual(self.saved, [expected])
        self.assertEqual(self.current, fixture())

    def test_apply_error_stays_private(self) -> None:
        def reject(data: dict) -> None:
            raise ValueError('private detail')

        dialog = SettingsDialog(self.current, reject)
        self.addCleanup(dialog.destroy)
        dialog.show_all()
        dialog.response(Gtk.ResponseType.OK)
        self.assertTrue(dialog.get_visible())
        self.assertTrue(dialog.error.get_text())
        self.assertNotIn('private detail', dialog.error.get_text())

    def check_connection(self, dialog: OnboardingDialog, expected: str) -> None:
        button = dialog.buttons['codex']
        loop = GLib.MainLoop()
        button.clicked()
        self.assertFalse(button.get_sensitive())
        button.connect('notify::sensitive', lambda *_: loop.quit())
        timeout = GLib.timeout_add_seconds(3, lambda: loop.quit() or True)
        loop.run()
        GLib.source_remove(timeout)
        self.assertEqual(dialog.status['codex'].get_text(), expected)

    def test_connection_failure_and_cancel(self) -> None:
        def reject() -> bool:
            raise RuntimeError('private detail')

        dialog = OnboardingDialog(self.current, self.saved.append, {'codex': reject})
        self.addCleanup(dialog.destroy)
        dialog.show_all()
        dialog.opt_ins['codex'].set_active(True)
        self.check_connection(dialog, 'Check sign-in')
        dialog.response(Gtk.ResponseType.CANCEL)
        self.assertFalse(self.saved)

    def test_manual_connection_only_after_consent(self) -> None:
        calls = []
        dialog = OnboardingDialog(self.current, self.saved.append, {'codex': lambda: calls.append(1) or True})
        self.addCleanup(dialog.destroy)
        dialog.show_all()
        button = dialog.buttons['codex']
        self.assertFalse(button.get_sensitive())
        button.clicked()
        dialog.opt_ins['codex'].set_active(True)
        self.assertEqual(calls, [])
        self.check_connection(dialog, 'Connected')
        self.assertEqual(calls, [1])
        dialog.response(Gtk.ResponseType.OK)
        expected = fixture()
        expected['providers']['codex']['enabled'] = True
        self.assertEqual(self.saved, [expected])
