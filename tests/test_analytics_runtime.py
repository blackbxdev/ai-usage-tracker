import os
from collections.abc import Callable
from dataclasses import replace
from unittest import skipUnless
from unittest.mock import Mock, patch

from ai_usage_tracker.contracts import MenuLine, Snapshot
from tests.test_analytics import NOW, router
from tests.test_architecture_runtime import Isolated
from tests.test_metrics import reading


@skipUnless(os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') == '1', 'Requires isolated Xvfb')
class AnalyticsRuntime(Isolated):
    def setUp(self) -> None:
        super().setUp()
        from ai_usage_tracker.desktop import Desktop

        self.data['updates']['automatic'] = False
        self.app = Desktop(backend=Mock(), deliver=self.sent.append)
        self.addCleanup(self.app.window.destroy)
        self.history = self.app.analytics
        self.history.clock = lambda: NOW + 900
        self.balance = self.enterContext(patch.object(self.app.router, 'poll', return_value=router(NOW, 1)))
        menu = (MenuLine('Session'), MenuLine('Reset'))
        self.quota = self.enterContext(patch.object(type(self.app.codex), 'poll'))
        self.quota.return_value = replace(reading(NOW, 80), menu=menu)
        # Run workers inline but retain owner-loop deliveries to exercise stale tickets.
        self.pending: list[Callable[[], None]] = []

        def enqueue(deliver: Callable[[Snapshot | None], None], result: Snapshot | None) -> None:
            self.pending.append(lambda: deliver(result))

        self.enterContext(patch.object(self.app.pool, 'submit', side_effect=lambda worker: worker()))
        self.enterContext(patch('ai_usage_tracker.app.GLib.idle_add', side_effect=enqueue))
        self.app.apply(self.data)
        self.flush()
        self.assertIsNotNone(self.history.usage)
        self.assertTrue(self.history.resets)
        self.balance.return_value = router(NOW + 900, 2)
        self.quota.return_value = replace(reading(NOW + 900, 70), menu=menu)

    def flush(self) -> None:
        while self.pending:
            self.pending.pop(0)()

    def poll(self) -> None:
        self.app.scheduler.tick(force=True)
        self.flush()

    def test_cached_codex_clock_change_preserves_pending_poll(self) -> None:
        self.app.open_analytics()
        self.data['general'].update(timezone='Asia/Tokyo', time_format='12h')
        with patch.object(self.history, 'accept') as accept, patch('ai_usage_tracker.readings.AlertMonitor.__call__') as alert:
            self.app.apply(self.data)
            menu = self.app.scheduler.views()['codex'].menu
            self.assertIn(MenuLine('Updated: Jan 15 Fri 5:00 PM (Asia/Tokyo)'), menu)
            self.assertIn(MenuLine('Resets: Jan 15 Fri 7:00 PM'), menu)
            self.quota.assert_called_once()
            self.app.scheduler.tick(force=True)
            self.data['general']['time_format'] = '24h'
            self.app.apply(self.data)
            menu = self.app.scheduler.views()['codex'].menu
            self.assertIn(MenuLine('Updated: Jan 15 Fri 17:00 (Asia/Tokyo)'), menu)
            self.assertIn(MenuLine('Resets: Jan 15 Fri 19:00'), menu)
            accept.assert_not_called()
            alert.assert_not_called()
        self.flush()
        self.assertEqual(self.quota.call_count, 2)
        self.assertEqual(self.history.codex[-1].at, NOW + 900)
        self.assertIn(MenuLine('Updated: Jan 15 Fri 17:15 (Asia/Tokyo)'), self.app.scheduler.views()['codex'].menu)

    def test_rejected_submissions_refresh_open_analytics(self) -> None:
        self.app.open_analytics()
        window = self.app.analytics_window
        assert window is not None
        with (patch.object(self.app.pool, 'submit', side_effect=RuntimeError),
              patch.object(window, 'refresh', wraps=window.refresh) as refresh):
            self.app.scheduler.tick(force=True)
            self.assertEqual(self.app.scheduler.views()['codex'].menu, (MenuLine('Refresh failed'),))
            self.assertIsNone(self.history.banked_resets)
            self.assertIsNone(self.history.usage)
            self.assertEqual(refresh.call_count, 2)
        self.poll()
        self.assertEqual(self.history.banked_resets, 0)
        self.assertIsNotNone(self.history.usage)

    def test_repeated_failure_notifies_only_failed_provider_with_window_closed(self) -> None:
        self.quota.side_effect = OSError
        with patch.object(self.history, 'invalidate', wraps=self.history.invalidate) as invalidate:
            self.poll()
            invalidate.assert_called_once_with('codex')
            invalidate.reset_mock()
            self.history.clock = lambda: NOW + 901
            self.balance.return_value = router(NOW + 901, 3)
            self.poll()
            invalidate.assert_called_once_with('codex')

    def test_router_failure_and_recovery_with_window_closed(self) -> None:
        self.balance.side_effect = OSError
        self.poll()
        self.assertIsNone(self.history.usage)
        self.assertEqual(self.history.router_after, NOW)
        self.assertEqual(self.history.router[-1].at, NOW)
        self.assertEqual(self.history.reset_since, {18000: NOW})
        self.assertEqual(self.history.banked_resets, 0)
        self.balance.side_effect = None
        self.poll()
        self.assertEqual(self.history.usage, self.balance.return_value.usage)
        self.assertEqual(len(self.history.router), 2)

    def test_codex_failure_and_recovery_with_window_closed(self) -> None:
        self.quota.side_effect = OSError
        self.poll()
        self.assertFalse(self.history.resets or self.history.reset_since)
        self.assertIsNone(self.history.banked_resets)
        self.assertEqual(self.history.codex[-1].at, NOW)
        self.assertEqual(self.history.usage, self.balance.return_value.usage)
        self.assertEqual(self.history.router_after, -1)
        self.quota.side_effect = None
        self.poll()
        self.assertEqual(self.history.reset_since, {18000: NOW + 900})
        self.assertEqual(self.history.banked_resets, 0)
        self.assertEqual(len(self.history.codex), 2)

    def test_disable_router(self) -> None:
        self.router['enabled'] = False
        self.app.apply(self.data)
        self.assertIsNone(self.history.usage)
        self.assertEqual(self.history.banked_resets, 0)
        self.assertTrue(self.history.router)

    def test_disable_codex(self) -> None:
        self.codex['enabled'] = False
        self.app.apply(self.data)
        self.assertFalse(self.history.resets or self.history.reset_since)
        self.assertIsNotNone(self.history.usage)
        self.assertTrue(self.history.codex)

    def test_change_source(self) -> None:
        self.router['credential_source'] = 'keyring'
        self.app.apply(self.data)
        self.assertIsNone(self.history.usage)
        self.assertEqual(self.history.banked_resets, 0)

    def test_change_workspace(self) -> None:
        self.router['workspace_id'] = 'example'
        self.app.apply(self.data)
        self.assertIsNone(self.history.usage)
        self.assertEqual(self.history.banked_resets, 0)

    def activate_keyring(self) -> None:
        self.router['credential_source'] = 'keyring'
        self.app.apply(self.data)
        self.flush()
        self.assertIsNotNone(self.history.usage)
        self.balance.return_value = router(NOW + 901, 3)
        self.history.clock = lambda: NOW + 902

    def submit_key(self) -> None:
        from gi.repository import Gtk

        dialog = self.app.settings()
        dialog.fields['openrouter.credential_source'].set_active_id('keyring')
        dialog.key_entry.set_text('sample-only')
        dialog.response(Gtk.ResponseType.OK)

    def test_key_replacement_keeps_codex_snapshot_and_recovers(self) -> None:
        self.activate_keyring()
        codex = self.app.scheduler.views()['codex']
        with patch('ai_usage_tracker.credentials.save_key') as write:
            self.submit_key()
        write.assert_called_once_with('sample-only')
        self.assertIsNone(self.app.dialog)
        self.assertIsNone(self.history.usage)
        self.assertIs(self.app.scheduler.views()['codex'], codex)
        self.flush()
        self.assertEqual(self.history.usage, self.balance.return_value.usage)

    def test_key_replacement_retires_only_router_even_if_config_save_fails(self) -> None:
        self.activate_keyring()
        self.quota.return_value = replace(reading(NOW + 901, 60), menu=self.quota.return_value.menu)
        self.app.scheduler.tick(force=True)
        with (patch('ai_usage_tracker.credentials.save_key') as write,
              patch('ai_usage_tracker.config.save_config', side_effect=OSError) as save):
            self.submit_key()
        write.assert_called_once()
        save.assert_called_once()
        self.assertIsNone(self.history.usage)
        self.flush()
        self.assertIsNone(self.history.usage)
        self.assertEqual(self.history.router[-1].at, NOW + 900)
        self.assertEqual(self.history.codex[-1].at, NOW + 901)
        self.balance.return_value = router(NOW + 902, 4, key='replacement')
        self.app.scheduler.tick()
        self.flush()
        self.assertEqual(self.history.usage, self.balance.return_value.usage)

    def test_failed_key_write_keeps_live_and_pending_router(self) -> None:
        self.activate_keyring()
        self.app.scheduler.tick(force=True)
        previous = self.history.usage
        with (patch('ai_usage_tracker.credentials.save_key', side_effect=OSError) as write,
              patch('ai_usage_tracker.config.save_config') as save):
            self.submit_key()
        write.assert_called_once()
        save.assert_not_called()
        self.assertIs(self.history.usage, previous)
        self.flush()
        self.assertEqual(self.history.usage, self.balance.return_value.usage)

    def test_inactive_keyring_write_preserves_environment_poll(self) -> None:
        self.app.scheduler.tick(force=True)
        previous = self.history.usage
        with patch('ai_usage_tracker.credentials.save_key') as write, patch('ai_usage_tracker.config.save_config', side_effect=OSError):
            self.submit_key()
        write.assert_called_once()
        self.assertIs(self.history.usage, previous)
        self.flush()
        self.assertEqual(self.history.usage, self.balance.return_value.usage)

    def test_connection_tests_and_retired_failures_leave_live_state_intact(self) -> None:
        self.balance.side_effect = self.quota.side_effect = OSError
        for provider in ('openrouter', 'codex'):
            self.assertFalse(self.app.test_provider(provider, self.data, None))
        self.app.scheduler.tick(force=True)
        retired, self.pending = self.pending, []
        self.router['decimals'] = 3
        self.codex['show_credits'] = False
        self.app.apply(self.data)
        for deliver in retired:
            deliver()
        self.assertIsNotNone(self.history.usage)
        self.assertEqual(self.history.banked_resets, 0)
        self.flush()
        self.assertIsNone(self.history.usage)
        self.assertFalse(self.history.resets)
