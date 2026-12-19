from __future__ import annotations

import os
import sys
import unittest
from collections.abc import Callable
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

if os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') != '1':
    raise unittest.SkipTest('requires isolated Xvfb')

from ai_usage_tracker import config, paths
from ai_usage_tracker.__main__ import main
from ai_usage_tracker.app import Runtime
from ai_usage_tracker.contracts import Settings, Snapshot, StripValue
from ai_usage_tracker.demo import demo_config
from ai_usage_tracker.ui import OnboardingDialog
from gi.repository import GLib, Gtk


class SyntheticProvider:
    placeholder = StripValue('...', 'Pending')

    def __init__(self, provider_id: str, failures: tuple[int, ...] = ()) -> None:
        self.provider_id = provider_id
        self.failures = failures
        self.calls = 0

    def poll(self, settings: Settings) -> Snapshot:
        self.calls += 1
        if self.calls in self.failures:
            raise TimeoutError('synthetic private detail')
        metric = settings.get('metric', 'balance')
        return Snapshot(StripValue(f'{metric}-{self.calls}', self.provider_id))


class ApplicationTests(unittest.TestCase):
    def setUp(self) -> None:
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=root, XDG_CONFIG_HOME=root + '/config',
                                     XDG_CACHE_HOME=root + '/cache', XDG_STATE_HOME=root + '/state',
                                     XDG_DATA_HOME=root + '/data', XDG_RUNTIME_DIR=root))
        for target in ('socket.getaddrinfo', 'socket.socket.connect', 'subprocess.Popen'):
            blocked = self.enterContext(patch(target, side_effect=AssertionError(target)))
            self.addCleanup(blocked.assert_not_called)

    def drive(self, start: Callable[[], int | None], step: Callable[[], bool]) -> None:
        deadline = monotonic() + 8
        errors: list[Exception] = []
        finished = False

        def advance() -> bool:
            nonlocal finished
            try:
                if monotonic() >= deadline:
                    self.fail('Timed out waiting for the next GTK transition')
                if not finished:
                    finished = step()
                return True
            except Exception as error:
                errors.append(error)
                for window in Gtk.Window.list_toplevels():
                    if window.get_title() and 'AI Usage Tracker' in window.get_title():
                        window.destroy()
                return False

        source = GLib.timeout_add(10, advance)
        try:
            status = start()
        finally:
            if not errors:
                GLib.source_remove(source)
        if errors:
            raise errors[0]
        self.assertTrue(finished, 'Application exited before completing the scenario')
        self.assertIn(status, (None, 0))

    def test_demo_entry_point_quits_without_touching_existing_profile(self) -> None:
        paths.config_dir().mkdir(parents=True)
        paths.config_path().write_bytes(b'not valid settings')

        def quit_when_ready() -> bool:
            window = next(w for w in Gtk.Window.list_toplevels() if w.get_title() == 'AI Usage Tracker Demo')
            widgets = window.get_child().get_children()
            if not any(isinstance(w, Gtk.Image) and w.get_visible() for w in widgets):
                return False
            buttons = [button for row in widgets if isinstance(row, Gtk.Box) for button in row.get_children()]
            next(button for button in buttons if button.get_label() == 'Quit').clicked()
            return True

        with patch.object(sys, 'argv', ['ai-usage-tracker', '--demo']):
            self.drive(main, quit_when_ready)
        self.assertEqual(paths.config_path().read_bytes(), b'not valid settings')
        self.assertFalse(paths.state_dir().exists())
        self.assertFalse(paths.cache_dir().exists())

    def test_onboarding_and_saved_metric_survive_restart_but_cancel_does_not(self) -> None:
        router = SyntheticProvider('openrouter')
        codex = SyntheticProvider('codex')
        runtime = Runtime(adapters=[router, codex])

        def configure() -> bool:
            if runtime.first_launch:
                dialog = next(w for w in Gtk.Window.list_toplevels() if isinstance(w, OnboardingDialog))
                dialog.opt_ins['codex'].set_active(True)
                self.assertFalse(paths.config_path().exists())
                self.assertEqual(codex.calls, 0)
                dialog.response(Gtk.ResponseType.OK)
                return False
            if 'weekly-1' not in runtime.details.get_text():
                return False
            edit = runtime.settings()
            edit.fields['codex.metric'].set_active_id('session')
            edit.response(Gtk.ResponseType.OK)
            cancel = runtime.settings()
            cancel.fields['openrouter.enabled'].set_active(True)
            cancel.response(Gtk.ResponseType.CANCEL)
            runtime.window.destroy()
            return True

        self.drive(runtime.run, configure)
        restarted = Runtime(adapters=[router, SyntheticProvider('codex')])

        def check_saved() -> bool:
            self.assertFalse(restarted.first_launch)
            if 'session-1' not in restarted.details.get_text():
                return False
            self.assertEqual(list(restarted.scheduler.views()), ['codex'])
            restarted.window.destroy()
            return True

        self.drive(restarted.run, check_saved)
        self.assertEqual(router.calls, 0)

    def test_refresh_isolates_stale_provider_and_recovers(self) -> None:
        settings = demo_config()
        settings['advanced']['stale_after_failures'] = 2
        config.save_config(settings)
        runtime = Runtime(adapters=[SyntheticProvider('openrouter', (2, 3)), SyntheticProvider('codex')])
        expected = [('balance-1', False), ('balance-1', True), ('!', True), ('balance-4', False)]
        round_number = 1

        def refresh() -> bool:
            nonlocal round_number
            text = runtime.details.get_text()
            self.assertNotIn('synthetic private detail', text)
            if f'weekly-{round_number}' not in text:
                return False
            value, failed = expected[round_number - 1]
            views = runtime.scheduler.views()
            if views['openrouter'].strip.text != value:
                return False
            if ('Refresh failed' in text) != failed:
                return False
            self.assertIn(value, text)
            if round_number == len(expected):
                runtime.window.destroy()
                return True
            round_number += 1
            runtime.refresh.clicked()
            return False

        self.drive(runtime.run, refresh)
