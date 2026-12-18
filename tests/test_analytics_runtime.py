import os
from collections.abc import Callable
from dataclasses import replace
from unittest import skipUnless
from unittest.mock import Mock, patch

from burnstrip.contracts import MenuLine, Snapshot
from tests.test_analytics import NOW, router
from tests.test_architecture_runtime import Isolated
from tests.test_metrics import reading


@skipUnless(os.environ.get('BURNSTRIP_TEST_XVFB') == '1', 'Requires isolated Xvfb')
class AnalyticsRuntime(Isolated):
    def setUp(self) -> None:
        super().setUp()
        from burnstrip.desktop import Desktop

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
        self.enterContext(patch('burnstrip.app.GLib.idle_add', side_effect=enqueue))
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
