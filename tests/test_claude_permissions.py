import json
import os
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ai_usage_tracker import claude_setup as setup, config, paths


class PermissionTests(unittest.TestCase):
    def setUp(self) -> None:
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home, XDG_CONFIG_HOME=home, XDG_STATE_HOME=home,
                                     XDG_CACHE_HOME=home, CLAUDE_CONFIG_DIR=home + '/custom'))
        self.path = setup.settings_path()
        self.folder = self.path.parent
        self.folder.mkdir()
        self.path.write_text('{}')
        self.folder.chmod(0o775)
        self.path.chmod(0o664)
        self.monitor = Mock()

    def modes(self) -> tuple[int, int]:
        return stat.S_IMODE(self.folder.stat().st_mode), stat.S_IMODE(self.path.stat().st_mode)

    def test_repair_only_group_write(self) -> None:
        for folder, file in [(0o775, 0o664), (0o770, 0o640), (0o700, 0o660)]:
            with self.subTest(folder=folder, file=file):
                self.folder.chmod(folder)
                self.path.chmod(file)
                with self.assertRaises(ValueError):
                    setup.configure(True, self.monitor)
                plan, _ = setup.preview()
                self.assertEqual(self.modes(), (folder, file))
                setup.repair(plan)
                self.assertEqual(self.modes(), (folder & ~0o020, file & ~0o020))
        self.monitor.assert_not_called()

    def test_invalid_file_blocks_folder_repair(self) -> None:
        for text in ['{', '{"statusLine":null}', '{"x":NaN}', '{"x":1,"x":2}', '[]']:
            self.path.write_text(text)
            with self.assertRaises(ValueError):
                setup.preview()
            self.assertEqual(self.modes(), (0o775, 0o664))
        self.path.write_text('{}')
        for folder, file in [(0o777, 0o664), (0o775, 0o666), (0o775, 0o440), (0o775, 0o4664)]:
            self.folder.chmod(folder)
            self.path.chmod(file)
            with self.assertRaises(ValueError):
                setup.preview()
            self.assertEqual(self.modes(), (folder, file))

    def test_links_fifo_foreign_owner_and_unsafe_roots(self) -> None:
        with patch('os.getuid', return_value=os.getuid() + 1), self.assertRaises(ValueError):
            setup.preview()
        link = Path.home() / 'alias'
        link.symlink_to(self.folder)
        for root in [str(link), 'relative', '/', str(self.folder / '..' / 'custom')]:
            with patch.dict(os.environ, CLAUDE_CONFIG_DIR=root), self.assertRaises(ValueError):
                setup.preview()
        other = Path.home() / 'original'
        other.hardlink_to(self.path)
        with self.assertRaises(ValueError):
            setup.preview()
        self.path.unlink()
        self.path.symlink_to(other)
        with self.assertRaises(ValueError):
            setup.preview()
        self.path.unlink()
        os.mkfifo(self.path)
        with self.assertRaises(ValueError):
            setup.preview()
        self.assertEqual(stat.S_IMODE(other.stat().st_mode), 0o664)

    def test_changed_targets_refused_before_first_chmod(self) -> None:
        plan, _ = setup.preview()
        with patch.dict(os.environ, CLAUDE_CONFIG_DIR=''), self.assertRaises(setup.SettingsChanged):
            setup.repair(plan)
        self.path.rename(self.folder / 'old')
        self.path.write_text('{}')
        self.path.chmod(0o664)
        with self.assertRaises(setup.SettingsChanged):
            setup.repair(plan)
        self.assertEqual(self.modes(), (0o775, 0o664))

    def test_missing_file_and_unrelated_sibling(self) -> None:
        sibling = self.path.rename(self.folder / 'other')
        plan, _ = setup.preview()
        self.assertEqual(plan.affected, (self.folder,))
        setup.configure(True, self.monitor, setup.repair(plan))
        self.assertEqual(self.modes(), (0o755, 0o600))
        self.assertEqual(stat.S_IMODE(sibling.stat().st_mode), 0o664)

    def test_monitor_failure_restores_content_not_shared_write(self) -> None:
        plan, _ = setup.preview()
        self.monitor.side_effect = OSError()
        with self.assertRaises(OSError):
            setup.configure(True, self.monitor, setup.repair(plan))
        self.assertEqual(config.read_document(self.path), {})
        self.assertEqual(self.modes(), (0o755, 0o600))

    @unittest.skipUnless(os.getenv('AI_USAGE_TRACKER_TEST_XVFB') == '1', 'isolated Xvfb only')
    def test_settings_clicks_capture_disconnect_restart(self) -> None:
        from ai_usage_tracker.desktop import Desktop, Gtk
        app = Desktop(backend=Mock())
        self.enterContext(patch.object(app.updates, 'tick'))
        self.addCleanup(app.window.destroy)
        form = app.settings()
        self.addCleanup(form.destroy)
        form.stack.set_visible_child_name('providers')
        form.tabs.set_current_page(2)

        def prompt() -> Gtk.MessageDialog:
            form.connection.clicked()
            return next(w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.MessageDialog)
                        and w.get_transient_for() == form)

        dialog = prompt()
        self.assertEqual(dialog.get_default_widget(), dialog.get_widget_for_response(Gtk.ResponseType.CANCEL))
        self.assertIn('~/custom\n~/custom/settings.json', dialog.get_property('secondary-text'))
        dialog.get_default_widget().clicked()
        prompt().response(Gtk.ResponseType.DELETE_EVENT)
        self.assertEqual(self.modes(), (0o775, 0o664))
        self.assertFalse(paths.config_path().exists())
        dialog = prompt()
        self.path.write_text('{"theme":"dark"}')
        dialog.get_widget_for_response(Gtk.ResponseType.OK).clicked()
        self.assertIn('changed', form.error.get_text())
        self.assertEqual(self.modes(), (0o775, 0o664))
        with patch('os.fchmod', side_effect=OSError('PRIVATE')):
            prompt().get_widget_for_response(Gtk.ResponseType.OK).clicked()
        self.assertNotIn('PRIVATE', form.error.get_text())
        self.assertFalse(paths.config_path().exists())
        button = prompt().get_widget_for_response(Gtk.ResponseType.OK)
        self.assertEqual(button.get_label(), 'Fix Permissions & Connect')
        button.clicked()
        self.assertEqual(self.modes(), (0o755, 0o600), form.error.get_text())
        self.assertTrue(config.load_config()['providers']['claude']['enabled'])
        payload = {'rate_limits': {'five_hour': {'used_percentage': 7, 'resets_at': int(time.time()) + 3600}}}
        command = setup.status_command()
        assert command is not None
        subprocess.run(['/bin/sh', '-c', command], input=json.dumps(payload), text=True,
                       capture_output=True, timeout=5, check=True)
        form.connection.refresh()
        self.assertIn('Receiving', form.connection.status.get_text())
        prompt().get_widget_for_response(Gtk.ResponseType.OK).clicked()
        self.assertEqual(config.read_document(self.path), {'theme': 'dark'})
        form.destroy()
        app.window.destroy()
        restarted = Desktop(backend=Mock())
        self.addCleanup(restarted.window.destroy)
        self.assertFalse(restarted.current['providers']['claude']['enabled'])

    @unittest.skipUnless(os.getenv('AI_USAGE_TRACKER_TEST_XVFB') == '1', 'isolated Xvfb only')
    def test_welcome_manual_forwarding_keeps_renderer(self) -> None:
        from ai_usage_tracker.desktop import Desktop, Gtk
        app = Desktop(backend=Mock())
        self.enterContext(patch.object(app.updates, 'tick'))
        self.addCleanup(app.window.destroy)
        form = app._onboard()
        form.show_all()
        self.addCleanup(form.destroy)
        original = '{"statusLine":{"type":"command","command":"touch ~/ran"}}'
        self.path.write_text(original)
        self.folder.chmod(0o700)
        form.connection.clicked()
        dialog = next(w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.MessageDialog)
                      and w.get_transient_for() == form)
        self.assertNotIn('touch', dialog.get_property('secondary-text'))
        next(w for w in dialog.get_message_area().get_children() if isinstance(w, Gtk.CheckButton)).clicked()
        dialog.get_widget_for_response(Gtk.ResponseType.OK).clicked()
        self.assertEqual(self.modes(), (0o700, 0o644))
        self.assertEqual(self.path.read_text(), original)
        self.assertFalse((Path.home() / 'ran').exists())
        self.assertTrue(config.load_config()['providers']['claude']['enabled'])
