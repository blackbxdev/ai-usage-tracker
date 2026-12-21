import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ai_usage_tracker import claude_setup as setup, config, paths


class SetupTests(unittest.TestCase):
    def setUp(self) -> None:
        home = self.enterContext(tempfile.TemporaryDirectory(prefix="test user's home "))
        self.enterContext(patch.dict(os.environ, HOME=home, XDG_CONFIG_HOME=home, XDG_STATE_HOME=home,
                                     XDG_CACHE_HOME=home, CLAUDE_CONFIG_DIR=''))
        self.path = setup.settings_path()
        self.monitor = Mock()

    def test_existing_renderer_and_later_preferences(self) -> None:
        renderer = 'touch "$HOME/ran"; printf \'%s\\n\' "custom"; cat; exit 7'
        line = {'type': 'command', 'command': renderer, 'padding': 1}
        config.write_document(self.path, {'statusLine': line, 'theme': 'light'}, replace=False)
        setup.configure(True, self.monitor)
        original = self.path.read_bytes()
        setup.configure(True, self.monitor)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertFalse((Path.home() / 'ran').exists())
        data = json.loads(original)
        payload = b'\x00raw\n' * 30000
        result = subprocess.run(['/bin/sh', '-c', data['statusLine']['command']], cwd=Path.home(),
                                input=payload, capture_output=True, timeout=5)
        self.assertEqual(result.stdout, b'custom\n' + payload)
        self.assertEqual(result.returncode, 7)
        data['theme'] = 'dark'
        data['statusLine']['padding'] = 5
        self.path.write_text(json.dumps(data))
        setup.configure(False, self.monitor)
        self.assertEqual(config.read_document(self.path), {'statusLine': {**line, 'padding': 5}, 'theme': 'dark'})

    def test_legacy_direct_and_conflict(self) -> None:
        line = {'type': 'command', 'command': setup.command(setup.CHECKOUT)}
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({'statusLine': line}))
        setup.configure(True, self.monitor)
        self.assertEqual(config.read_document(self.path)['statusLine'], line)
        line['command'] += ' # my edit'
        self.path.write_text(json.dumps({'statusLine': line}))
        for enabled in (True, False):
            with self.assertRaises(ValueError):
                setup.configure(enabled, self.monitor)
        self.assertEqual(config.read_document(self.path)['statusLine'], line)

    def test_tracker_failure_rolls_back(self) -> None:
        self.monitor.side_effect = OSError()
        with self.assertRaises(OSError):
            setup.configure(True, self.monitor)
        self.assertFalse(self.path.exists())

    def test_external_edit_after_staging_survives_publication(self) -> None:
        self.path.parent.mkdir()
        sync = os.fsync
        edited = '{"theme":"dark","env":{"SAMPLE":"changed"}}'
        for operation in ('connect', 'disconnect', 'rollback', 'create'):
            with self.subTest(operation=operation):
                self.path.unlink(missing_ok=True)
                if operation != 'create':
                    self.path.write_text('{"theme":"light"}')
                if operation == 'disconnect':
                    setup.configure(True, self.monitor)
                monitor = Mock(side_effect=OSError() if operation == 'rollback' else None)
                remaining = 2 if operation == 'rollback' else 1

                def edit(fd: int) -> None:
                    nonlocal remaining
                    sync(fd)
                    remaining -= 1
                    if remaining == 0:
                        self.path.write_text(edited)

                with patch('os.fsync', edit), self.assertRaises(setup.SettingsChanged):
                    setup.configure(operation != 'disconnect', monitor)
                self.assertEqual(self.path.read_text(), edited)
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])
                if operation != 'rollback':
                    monitor.assert_not_called()

    @unittest.skipUnless(os.getenv('AI_USAGE_TRACKER_TEST_XVFB') == '1', 'isolated Xvfb only')
    def test_disconnect_keeps_edited_direct_line_across_restart(self) -> None:
        from ai_usage_tracker.desktop import Desktop, Gtk
        app = Desktop(backend=Mock())
        self.enterContext(patch.object(app.updates, 'tick'))
        form = app.settings()
        self.addCleanup(app.window.destroy)
        self.addCleanup(form.destroy)

        def confirm() -> str:
            form.connection.clicked()
            prompt = next(w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.MessageDialog)
                          and w.get_transient_for() == form)
            message = prompt.get_property('secondary-text')
            prompt.get_widget_for_response(Gtk.ResponseType.OK).clicked()
            return message

        confirm()
        self.assertTrue(config.load_config()['providers']['claude']['enabled'])
        data = json.loads(self.path.read_text())
        data['statusLine']['padding'] = 2
        edited = json.dumps(data)
        self.path.write_text(edited)
        warning = confirm()
        self.assertFalse(config.load_config()['providers']['claude']['enabled'], form.error.get_text())
        self.assertIn('unchanged', warning)
        form.connection.refresh()
        self.assertIn('status line', form.connection.status.get_text())
        self.assertEqual(self.path.read_text(), edited)
        form.destroy()
        app.window.destroy()
        restarted = Desktop(backend=Mock())
        self.addCleanup(restarted.window.destroy)
        self.assertFalse(restarted.current['providers']['claude']['enabled'])
        reopened = restarted.settings()
        self.addCleanup(reopened.destroy)
        self.assertEqual(reopened.connection.get_label(), 'Connect Claude Code')

    def test_concurrent_change_survives_failed_save(self) -> None:
        def changed(_: bool) -> None:
            self.path.write_text('{"theme":"dark"}')
            raise OSError()

        with self.assertRaises(setup.SettingsChanged):
            setup.configure(True, changed)
        self.assertEqual(config.read_document(self.path), {'theme': 'dark'})

    def test_settings_write_failure_does_not_enable(self) -> None:
        with patch('os.fsync', side_effect=OSError()):
            with self.assertRaises(OSError):
                setup.configure(True, self.monitor)
        self.monitor.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_reject_unsafe_or_invalid_settings(self) -> None:
        self.path.parent.mkdir()
        for text in ['[]', '{', '{"statusLine":null}', '{"x":1,"x":2}', '{"x":NaN}',
                     '{"statusLine":{"type":"command","command":" "}}']:
            self.path.write_text(text)
            with self.assertRaises(ValueError):
                setup.configure(True, self.monitor)
            self.assertEqual(self.path.read_text(), text)
        self.path.unlink()
        self.path.symlink_to(Path.home() / 'absent')
        with self.assertRaises(ValueError):
            setup.configure(True, self.monitor)
        self.monitor.assert_not_called()

    @unittest.skipUnless(os.getenv('AI_USAGE_TRACKER_TEST_XVFB') == '1', 'isolated Xvfb only')
    def test_desktop_consent_and_disconnect(self) -> None:
        from ai_usage_tracker.desktop import Desktop, Gtk
        app = Desktop(backend=Mock())
        self.addCleanup(app.window.destroy)
        self.enterContext(patch.object(app.updates, 'tick'))
        form = app._onboard()
        form.show_all()
        form.opt_ins['codex'].set_active(True)

        def click(response: int, *, manual: bool = False) -> None:
            form.connection.clicked()
            prompt = next(w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.MessageDialog)
                          and w.get_transient_for() == form)
            if manual:
                next(w for w in prompt.get_message_area().get_children() if isinstance(w, Gtk.CheckButton)).clicked()
            prompt.get_widget_for_response(response).clicked()

        click(Gtk.ResponseType.CANCEL)
        self.assertFalse(self.path.exists())
        self.assertFalse(paths.config_path().exists())
        self.path.parent.mkdir()
        self.path.write_text('{}')
        sync = os.fsync

        def edit(fd: int) -> None:
            sync(fd)
            self.path.write_text('{"theme":"dark"}')

        with patch('os.fsync', edit):
            click(Gtk.ResponseType.OK)
        self.assertIn('try again', form.error.get_text())
        self.assertFalse(paths.config_path().exists())
        self.assertEqual(self.path.read_text(), '{"theme":"dark"}')
        click(Gtk.ResponseType.OK)
        self.assertIn('Waiting', form.connection.status.get_text(), form.error.get_text())
        form.response(Gtk.ResponseType.CANCEL)
        self.assertFalse(config.load_config()['providers']['codex']['enabled'])
        self.assertTrue(config.load_config()['providers']['claude']['enabled'])
        form = app.settings()
        form.stack.set_visible_child_name('providers')
        form.tabs.set_current_page(2)
        now = time.time()
        sample = {'observed_at': now, 'five_hour': {'used_percentage': 5, 'resets_at': int(now) + 3600}}
        config.write_document(paths.state_dir() / 'claude.json', sample, replace=True)
        form.connection.refresh()
        self.assertIn('Receiving', form.connection.status.get_text())
        with patch('ai_usage_tracker.ui.claude.time', return_value=now + 901):
            form.connection.refresh()
            self.assertIn('Stale', form.connection.status.get_text())
        click(Gtk.ResponseType.OK)
        self.assertFalse(config.load_config()['providers']['claude']['enabled'])
        self.assertNotIn('statusLine', config.read_document(self.path))
        legacy = '{"statusLine":{"type":"command","command":"my-status.sh"}}'
        self.path.write_text(legacy)
        click(Gtk.ResponseType.OK, manual=True)
        self.assertTrue(config.load_config()['providers']['claude']['enabled'])
        self.assertEqual(self.path.read_text(), legacy)
        self.path.write_text('{')
        click(Gtk.ResponseType.OK)
        self.assertFalse(config.load_config()['providers']['claude']['enabled'])
        self.assertEqual(self.path.read_text(), '{')
        form.destroy()
