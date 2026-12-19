import os
import unittest
from threading import get_ident

if os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') != '1':
    raise unittest.SkipTest('Requires isolated Xvfb')

from ai_usage_tracker.config import default_config
from ai_usage_tracker.ui import OnboardingDialog, SettingsDialog
from gi.repository import GLib, Gtk


class IntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.saved = []
        self.keys = []
        self.calls = []

    def probe(self, provider: str, draft: dict, value: str | None) -> bool:
        self.calls.append((provider, draft, value, get_ident()))
        return True

    def open_dialog(self, kind, **callbacks):
        dialog = kind(default_config(), self.saved.append, **callbacks)
        self.addCleanup(dialog.destroy)
        dialog.show_all()
        return dialog

    def probe_once(self, dialog, provider: str) -> None:
        button = dialog.buttons[provider]
        self.assertTrue(button.get_sensitive())
        button.clicked()
        self.assertFalse(button.get_sensitive())
        loop = GLib.MainLoop()
        button.connect('notify::sensitive', lambda *_: loop.quit())
        timeout = GLib.timeout_add_seconds(3, lambda: loop.quit() or True)
        loop.run()
        GLib.source_remove(timeout)
        self.assertEqual(dialog.status[provider].get_text(), 'Connected')

    def test_keyring_draft_only_until_save(self) -> None:
        for kind in (OnboardingDialog, SettingsDialog):
            dialog = self.open_dialog(kind, test_provider=self.probe, save_key=self.keys.append)
            self.assertFalse(dialog.buttons['openrouter'].get_sensitive())
            dialog.opt_ins['openrouter'].set_active(True)
            dialog.fields['openrouter.credential_source'].set_active_id('keyring')
            dialog.fields['openrouter.workspace_id'].set_text('ws_fixture')
            self.assertFalse(dialog.key_entry.get_visibility())
            self.assertTrue(dialog.key_entry.get_visible())
            dialog.key_entry.set_text('sample-only')
            self.probe_once(dialog, 'openrouter')
            provider, data, transient, thread = self.calls.pop()
            self.assertNotEqual(thread, get_ident())
            self.assertEqual((provider, transient), ('openrouter', 'sample-only'))
            self.assertNotIn('sample-only', str(data))
            self.assertEqual(data['providers'][provider]['workspace_id'], 'ws_fixture')
            self.assertFalse(self.keys or self.saved)
            dialog.response(Gtk.ResponseType.OK)
            self.assertEqual(self.keys.pop(), 'sample-only')
            self.assertEqual(self.saved.pop(), data)

    def test_source_switch_and_codex_never_receive_key(self) -> None:
        dialog = self.open_dialog(SettingsDialog, test_provider=self.probe, save_key=self.keys.append)
        for check in dialog.opt_ins.values():
            check.set_active(True)
        source = dialog.fields['openrouter.credential_source']
        source.set_active_id('keyring')
        dialog.key_entry.set_text('sample-only')
        self.probe_once(dialog, 'codex')
        source.set_active_id('environment')
        self.assertEqual(dialog.key_entry.get_text(), '')
        self.probe_once(dialog, 'openrouter')
        self.assertTrue(all(call[2] is None for call in self.calls))
        dialog.response(Gtk.ResponseType.OK)
        self.assertFalse(self.keys)

    def test_no_callbacks_no_external_controls(self) -> None:
        dialog = self.open_dialog(SettingsDialog)
        dialog.opt_ins['openrouter'].set_active(True)
        dialog.fields['openrouter.credential_source'].set_active_id('keyring')
        self.assertFalse(dialog.key_entry.get_visible())
        self.assertFalse(dialog.buttons['openrouter'].get_sensitive())
        self.assertFalse(dialog.migrate_button.get_visible())

    def test_migration_is_explicit_and_does_not_enable_providers(self) -> None:
        data = default_config()
        data['providers']['codex'].update(enabled=True, warning_percent=22.5)
        data['advanced']['stale_after_failures'] = 8
        for kind in (OnboardingDialog, SettingsDialog):
            dialog = self.open_dialog(kind, migrate=lambda: data)
            self.assertEqual(dialog.collect(), default_config())
            dialog.migrate_button.clicked()
            draft = dialog.collect()
            assert draft is not None
            self.assertEqual(draft['advanced']['stale_after_failures'], 8)
            self.assertEqual(draft['providers']['codex']['warning_percent'], 22.5)
            self.assertFalse(draft['providers']['codex']['enabled'])
            dialog.response(Gtk.ResponseType.CANCEL)
            self.assertFalse(self.saved)

    def test_invalid_gap_blocks_apply_and_key_save(self) -> None:
        dialog = self.open_dialog(SettingsDialog, save_key=self.keys.append)
        dialog.opt_ins['openrouter'].set_active(True)
        dialog.fields['openrouter.credential_source'].set_active_id('keyring')
        dialog.key_entry.set_text('sample-only')
        dialog.fields['openrouter.refresh_seconds'].set_text('90')
        dialog.response(Gtk.ResponseType.OK)
        self.assertTrue(dialog.error.get_text())
        self.assertFalse(self.saved or self.keys)

    def test_keyring_error_clears_entry_and_blocks_apply(self) -> None:
        def reject(value: str) -> None:
            raise ValueError(value)

        dialog = self.open_dialog(OnboardingDialog, save_key=reject)
        dialog.opt_ins['openrouter'].set_active(True)
        dialog.fields['openrouter.credential_source'].set_active_id('keyring')
        dialog.key_entry.set_text('sample-only')
        dialog.response(Gtk.ResponseType.OK)
        self.assertEqual(dialog.key_entry.get_text(), '')
        self.assertNotIn('sample-only', dialog.error.get_text())
        self.assertFalse(self.saved)
