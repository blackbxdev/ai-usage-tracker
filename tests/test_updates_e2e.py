"""Exercise desktop update flows with real GTK, worker, checker and XDG storage."""
from __future__ import annotations

import os
import unittest
from functools import partial
from queue import Queue
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

if os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') != '1':
    raise unittest.SkipTest('requires isolated Xvfb')

from ai_usage_tracker import config, paths
from ai_usage_tracker.app import Runtime
from ai_usage_tracker.desktop import Desktop
from ai_usage_tracker.notifications import Alert
from ai_usage_tracker.updates.controller import Controller
from gi.repository import Gio, GLib, Gtk


class UpdateFlows(unittest.TestCase):
    def setUp(self) -> None:
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=root, XDG_CONFIG_HOME=root + '/config',
                                     XDG_CACHE_HOME=root + '/cache', XDG_STATE_HOME=root + '/state',
                                     XDG_DATA_HOME=root + '/data', XDG_RUNTIME_DIR=root))
        for target in ('socket.getaddrinfo', 'socket.socket.connect', 'subprocess.Popen'):
            blocked = self.enterContext(patch(target, side_effect=AssertionError(target)))
            self.addCleanup(blocked.assert_not_called)
        self.launch = self.enterContext(patch.object(Gio.AppInfo, 'launch_default_for_uri'))
        self.http = self.enterContext(patch('http.client.HTTPSConnection'))
        self.response = self.http.return_value.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = (b'{"tag_name":"v2.10.0","draft":false,"prerelease":false,'
                                           b'"body":"<b>Plain</b> & safe","html_url":"https://invalid.test"}')
        self.now = 1_800_000_000

        def clock() -> int:
            return self.now

        self.enterContext(patch('ai_usage_tracker.desktop.Controller', partial(Controller, clock=clock, monotonic=clock)))
        self.alerts: Queue[Alert] = Queue()
        self.cache = paths.state_dir() / 'updates.json'

    def desktop(self) -> Desktop:
        app = Desktop(backend=Mock(), deliver=self.alerts.put)
        self.addCleanup(app.window.destroy)
        app._activate()
        return app

    def finish_check(self, app: Desktop) -> None:
        controller = app.updates
        assert controller is not None
        self.assertEqual(controller.snapshot()['status'], 'busy')
        loop = GLib.MainLoop()
        unsubscribe = controller.subscribe(lambda: loop.quit())
        timeout = GLib.timeout_source_new(5000)
        timeout.set_callback(lambda _: loop.quit())
        timeout.attach(None)
        try:
            loop.run()
        finally:
            timeout.destroy()
            unsubscribe()
        self.assertNotEqual(controller.snapshot()['status'], 'busy')

    def rows(self, app: Desktop) -> list[Gtk.MenuItem]:
        menu = app.tray.menu
        assert menu is not None
        return [item for item in menu.get_children() if 'v2.10.0' in (item.get_label() or '')]

    def test_manual_check_opens_plain_notes_and_skip_survives_restart(self) -> None:
        app = self.desktop()
        settings = app.settings()
        settings.fields['updates.automatic'].set_active(False)
        settings.fields['updates.interval_hours'].set_active_id('48')
        settings.response(Gtk.ResponseType.OK)
        self.now += 60
        app._tick()
        self.http.assert_not_called()
        page = app.settings().updates_page
        page.check.clicked()
        self.assertFalse(page.check.get_sensitive())
        self.finish_check(app)
        self.alerts.get(timeout=3)
        app.settings().destroy()
        row, = self.rows(app)
        row.activate()
        assert app.dialog is not None
        self.assertEqual(app.dialog.stack.get_visible_child_name(), 'updates')
        page = app.dialog.updates_page
        notes = page.notes.get_buffer()
        self.assertEqual(notes.get_text(*notes.get_bounds(), False), '<b>Plain</b> & safe')
        page.view.clicked()
        self.launch.assert_called_once_with('https://github.com/blackbxdev/ai-usage-tracker/releases/tag/v2.10.0', None)
        page.skip.clicked()
        self.assertFalse(self.rows(app))
        app.window.destroy()
        self.assertEqual(self.cache.stat().st_mode & 0o777, 0o600)
        restarted = self.desktop()
        self.assertFalse(restarted.current['updates']['automatic'])
        self.assertEqual(restarted.current['updates']['interval_hours'], 48)
        self.assertIn('skipped', restarted.settings().updates_page.status.get_text())
        self.assertFalse(self.rows(restarted))
        self.http.assert_called_once()

    def test_rate_limit_survives_restart_and_recovers_automatically(self) -> None:
        config.save_config(config.default_config())
        self.response.status = 429
        self.response.headers = {'Retry-After': '7200'}
        app = self.desktop()
        self.now += 59
        app._tick()
        self.http.assert_not_called()
        self.now += 1
        app._tick()
        self.finish_check(app)
        self.assertIn('Offline', app.settings().updates_page.status.get_text())
        app.window.destroy()
        restarted = self.desktop()
        page = restarted.settings().updates_page
        self.now += 7199
        restarted._tick()
        self.assertFalse(page.check.get_sensitive())
        self.assertIn('Retry at', page.status.get_text())
        self.http.assert_called_once()
        self.assertTrue(self.alerts.empty())
        self.response.status = 200
        self.now += 1
        restarted._tick()
        self.finish_check(restarted)
        self.assertTrue(page.check.get_sensitive())
        self.assertEqual(len(self.rows(restarted)), 1)
        self.assertEqual(self.http.call_count, 2)

    def test_reminder_restores_row_after_24_hours_without_refetch(self) -> None:
        prefs = config.default_config()
        prefs['updates']['automatic'] = False
        config.save_config(prefs)
        app = self.desktop()
        page = app.settings().updates_page
        page.check.clicked()
        self.finish_check(app)
        self.alerts.get(timeout=3)
        page.remind.clicked()
        app.window.destroy()
        restarted = self.desktop()
        self.now += 86399
        restarted._tick()
        self.assertFalse(self.rows(restarted))
        self.assertIn('Reminder', restarted.settings().updates_page.status.get_text())
        self.now += 1
        restarted._tick()
        self.alerts.get(timeout=3)
        self.assertEqual(len(self.rows(restarted)), 1)
        self.http.assert_called_once()

    def test_demo_save_never_checks_or_creates_update_state(self) -> None:
        demo = Runtime(demo=True)
        self.addCleanup(demo.window.destroy)
        dialog = demo.settings()
        self.assertIsNone(dialog.stack.get_child_by_name('updates'))
        dialog.response(Gtk.ResponseType.OK)
        self.now += 86400
        demo._tick()
        self.assertIsNone(demo.updates)
        self.http.assert_not_called()
        self.assertFalse(self.cache.exists())
        self.assertFalse(paths.config_path().exists())
