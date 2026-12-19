from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from tempfile import TemporaryDirectory
from threading import get_ident
from typing import TYPE_CHECKING
from unittest import TestCase, skipUnless
from unittest.mock import patch

from ai_usage_tracker import config, paths
from ai_usage_tracker.contracts import Settings, Snapshot, StripValue
from ai_usage_tracker.demo import SampleCodex, SampleOpenRouter, demo_config

XVFB = os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') == '1'
if TYPE_CHECKING or XVFB:
    from ai_usage_tracker.__main__ import main
    from ai_usage_tracker.app import Runtime
    from ai_usage_tracker.ui import OnboardingDialog
    from ai_usage_tracker.ui.preview import render
    from gi.repository import GLib, Gtk


class DemoTests(TestCase):
    def test_valid_samples_follow_display_preferences(self) -> None:
        prefs = config.validate_config(demo_config())['providers']
        prefs['openrouter']['decimals'] = 1
        prefs['codex']['metric'] = 'session'
        prefs['codex']['show_credits'] = False
        self.assertEqual(SampleOpenRouter().poll(prefs['openrouter']).strip.text, '$42.8')
        sample = SampleCodex().poll(prefs['codex'])
        self.assertEqual(sample.strip.text, '38%')
        self.assertFalse(sample.menu)


class Probe:
    provider_id = 'codex'
    placeholder = StripValue('--%', 'Waiting')

    def __init__(self) -> None:
        self.calls: list[int] = []

    def poll(self, settings: Settings) -> Snapshot:
        self.calls.append(get_ident())
        return Snapshot(StripValue('sample', 'Injected'))


@skipUnless(XVFB, 'Requires isolated Xvfb')
class RuntimeTests(TestCase):
    def setUp(self) -> None:
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=root, XDG_CONFIG_HOME=root + '/config',
                                     XDG_STATE_HOME=root + '/state', XDG_CACHE_HOME=root + '/cache'))
        self.probe = Probe()

    def drive(self, runtime: Runtime, step: Callable[[], bool]) -> None:
        errors: list[Exception] = []

        def advance() -> bool:
            try:
                return step()
            except Exception as exc:
                errors.append(exc)
                runtime.window.destroy()
                return False

        def expire() -> None:
            errors.append(TimeoutError('Runtime did not close'))
            runtime.window.destroy()

        deadline = GLib.timeout_add(5000, expire)
        GLib.timeout_add(10, advance)
        runtime.run()
        if not errors or not isinstance(errors[0], TimeoutError):
            GLib.source_remove(deadline)
        if errors:
            raise errors[0]
        self.assertTrue(runtime.closed)

    def test_demo_cli_and_settings_never_touch_disk_or_adapters(self) -> None:
        with patch.object(config, 'load_config') as load, patch.object(config, 'save_config') as save, \
                patch('socket.socket.connect', side_effect=AssertionError) as connect:
            runtime = Runtime(demo=True, adapters=[self.probe])
            edited = False

            def step() -> bool:
                nonlocal edited
                if not runtime.strip.get_visible():
                    return True
                self.assertEqual(runtime.strip.get_pixbuf().get_height(), 22)
                if not edited:
                    self.assertIn('Weekly: 74%', runtime.details.get_text())
                    dialog = runtime.settings()
                    dialog.fields['codex.metric'].set_active_id('session')
                    dialog.fields['openrouter.enabled'].set_active(False)
                    dialog.response(Gtk.ResponseType.OK)
                    edited = True
                    return True
                self.assertIn('Session: 38%', runtime.details.get_text())
                self.assertEqual(list(runtime.scheduler.views()), ['codex'])
                runtime.window.destroy()
                return False

            self.drive(runtime, step)
            with patch.object(sys, 'argv', ['ai-usage-tracker', '--demo']), patch('ai_usage_tracker.app.Runtime') as factory:
                self.assertEqual(main(), 0)
                factory.assert_called_once_with(demo=True)
                factory.return_value.run.assert_called_once()
            load.assert_not_called()
            save.assert_not_called()
            connect.assert_not_called()
        self.assertFalse(self.probe.calls)
        for path in (paths.config_dir(), paths.cache_dir(), paths.state_dir()):
            self.assertFalse(path.exists())

    def test_onboarding_cancel_does_not_poll_or_save(self) -> None:
        runtime = Runtime(adapters=[self.probe])

        def cancel() -> bool:
            dialog = next(w for w in Gtk.Window.list_toplevels() if isinstance(w, OnboardingDialog))
            dialog.opt_ins['codex'].set_active(True)
            dialog.response(Gtk.ResponseType.CANCEL)
            return False

        self.drive(runtime, cancel)
        self.assertFalse(paths.config_path().exists())
        self.assertFalse(self.probe.calls)

    def test_consent_starts_worker_and_renders_on_owner(self) -> None:
        draws: list[tuple[int, str]] = []

        def renderer(data: config.Config, views: Mapping[str, Snapshot]):
            draws.append((get_ident(), views['codex'].strip.text))
            return render(dict(data), False)

        runtime = Runtime(adapters=[self.probe], renderer=renderer)

        def accept() -> bool:
            if runtime.first_launch:
                dialog = next(w for w in Gtk.Window.list_toplevels() if isinstance(w, OnboardingDialog))
                self.assertFalse(self.probe.calls)
                self.assertFalse(dialog.opt_ins['codex'].get_active())
                dialog.opt_ins['codex'].set_active(True)
                dialog.response(Gtk.ResponseType.OK)
                return True
            if 'sample' not in runtime.details.get_text():
                return True
            self.assertIn('OpenRouter integration unavailable', runtime.details.get_text())
            runtime.window.destroy()
            return False

        self.drive(runtime, accept)
        self.assertEqual(draws[-1], (get_ident(), 'sample'))
        self.assertNotIn(get_ident(), self.probe.calls)
        self.assertTrue(config.load_config()['providers']['codex']['enabled'])

    def test_saved_opt_in_without_adapter_is_unavailable_not_demo(self) -> None:
        config.save_config(demo_config())
        runtime = Runtime()

        def check() -> bool:
            self.assertFalse(runtime.first_launch)
            self.assertEqual(runtime.details.get_text().count('integration unavailable'), 2)
            self.assertFalse(runtime.refresh.get_sensitive())
            self.assertFalse(runtime.strip.get_visible())
            runtime.window.destroy()
            return False

        self.drive(runtime, check)
