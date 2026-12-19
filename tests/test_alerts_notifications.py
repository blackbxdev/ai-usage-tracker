from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ai_usage_tracker.config import default_config, read_document
from ai_usage_tracker.monitoring import Quota, Spending, Window
from ai_usage_tracker.notifications import Alert, AlertMonitor


def weekly(at: float, percent: float, scope: str = 'fixture') -> Quota:
    return Quota(at, scope, (Window(604800, percent),))


class NotificationTests(TestCase):
    def setUp(self) -> None:
        self.path = Path(self.enterContext(TemporaryDirectory())) / 'alerts.json'
        self.sent: list[Alert] = []
        self.monitor = AlertMonitor(self.sent.append, self.path)
        self.config = default_config()
        self.router = self.config['providers']['openrouter']
        self.codex = self.config['providers']['codex']
        self.router['enabled'] = self.codex['enabled'] = True

    def spend(self, at: float, total: str) -> None:
        self.monitor(Spending(at, Decimal(total), Decimal('987.65')), self.config)

    def test_burn_cooldown_survives_quiet_interval(self) -> None:
        self.router.update(cooldown_seconds=90, burn_alert_per_minute='2.00')
        self.spend(0, '0')
        self.spend(30, '1')
        self.spend(60, '1')
        self.spend(90, '2')
        self.assertEqual(len(self.sent), 1)
        self.spend(120, '3')
        self.assertEqual(len(self.sent), 2)
        self.assertNotIn('987.65', self.path.read_text())

    def test_muted_burn_still_returns_analysis(self) -> None:
        self.router['alerts_enabled'] = False
        self.spend(0, '0')
        burn = self.monitor(Spending(30, Decimal(1), Decimal(0)), self.config)
        assert burn is not None
        self.assertEqual(burn.per_minute, 2)
        self.assertFalse(self.sent)

    def test_all_switches_gate_delivery_and_state(self) -> None:
        self.config['notifications']['enabled'] = False
        self.monitor(weekly(1, 0), self.config)
        self.config['notifications']['enabled'] = True
        self.codex['enabled'] = False
        self.monitor(weekly(2, 0), self.config)
        self.codex.update(enabled=True, alerts_enabled=False)
        self.monitor(weekly(3, 0), self.config)
        self.assertFalse(self.sent)
        self.assertFalse(self.path.exists())

    def test_custom_thresholds_escalate_and_recover_once(self) -> None:
        self.codex.update(warning_percent=32, critical_percent=8)
        for at, remaining in enumerate((33, 32, 30, 8, 0, 90, 90)):
            self.monitor(weekly(at, remaining), self.config)
        self.assertEqual([a.critical for a in self.sent], [False, True, True, False])
        self.assertTrue(self.sent[-1].recovery)

    def test_reload_and_scope_separation(self) -> None:
        self.monitor(weekly(1, 10), self.config)
        restarted = AlertMonitor(self.sent.append, self.path)
        restarted(weekly(2, 10), self.config)
        restarted(weekly(3, 10, 'other'), self.config)
        self.assertEqual(len(self.sent), 2)
        self.assertNotIn('fixture', self.path.read_text())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_window_cooldowns_independent_of_display_metric(self) -> None:
        self.monitor(weekly(1, 10), self.config)
        self.monitor(Quota(2, 'fixture', (Window(18000, 3), Window(604800, 10))), self.config)
        self.assertEqual([a.critical for a in self.sent], [False, True])

    def test_exhaustion_without_windows_and_explicit_recovery(self) -> None:
        self.monitor(Quota(1, 'fixture', allowed=False), self.config)
        self.monitor(Quota(2, 'fixture'), self.config)
        self.assertEqual(len(self.sent), 1)
        self.monitor(Quota(3, 'fixture', allowed=True), self.config)
        self.assertEqual([a.recovery for a in self.sent], [False, True])

    def test_critical_nonempty_window_does_not_hide_blocked_requests(self) -> None:
        windows = (Window(604800, 3),)
        self.monitor(Quota(1, 'fixture', windows, allowed=False), self.config)
        self.assertEqual([alert.body for alert in self.sent], ['3% remaining.', 'Requests are limited.'])
        restarted = AlertMonitor(self.sent.append, self.path)
        restarted(Quota(2, 'fixture', windows, allowed=False), self.config)
        self.assertEqual(len(self.sent), 2)

    def test_simultaneous_transitions_do_not_duplicate_global_alert(self) -> None:
        for at, reached in enumerate((True, False)):
            sample = Quota(at, 'fixture', (Window(604800, 0 if reached else 80),), limit_reached=reached)
            self.monitor(sample, self.config)
        self.assertEqual([a.recovery for a in self.sent], [False, True])

    def test_muted_recovery_not_replayed(self) -> None:
        self.monitor(weekly(1, 3), self.config)
        self.config['notifications']['recovery'] = False
        self.monitor(weekly(2, 90), self.config)
        self.config['notifications']['recovery'] = True
        self.monitor(weekly(3, 90), self.config)
        self.assertEqual(len(self.sent), 1)

    def test_migrated_cooldown_and_clock_rollback(self) -> None:
        self.path.write_text('{"codex:0123456789abcdef:window:604800":{"level":1,"last_sent":100}}')
        monitor = AlertMonitor(self.sent.append, self.path)
        monitor(weekly(101, 10, '0123456789abcdef'), self.config)
        self.assertFalse(self.sent)
        monitor(weekly(90, 10, '0123456789abcdef'), self.config)
        self.assertEqual(len(self.sent), 1)

    def test_bad_state_is_nonfatal(self) -> None:
        self.path.write_text('{"openrouter-burn":{"level":true,"last_sent":1}}')
        monitor = AlertMonitor(self.sent.append, self.path)
        self.assertIsNotNone(monitor.warning)
        monitor(weekly(1, 3), self.config)
        self.assertNotIn('openrouter-burn', read_document(self.path))

    def test_save_failure_retains_cooldown(self) -> None:
        with patch('ai_usage_tracker.notifications.write_document', side_effect=PermissionError):
            self.monitor(weekly(1, 3), self.config)
            self.monitor(weekly(2, 3), self.config)
        self.assertEqual(len(self.sent), 1)
        self.assertIsNotNone(self.monitor.warning)

    def test_failed_delivery_can_retry(self) -> None:
        attempts: list[Alert] = []

        def deliver(alert: Alert) -> None:
            attempts.append(alert)
            if len(attempts) == 1:
                raise OSError
            self.sent.append(alert)

        monitor = AlertMonitor(deliver, self.path)
        monitor(weekly(1, 3), self.config)
        self.assertIsNotNone(monitor.warning)
        monitor(weekly(2, 3), self.config)
        self.assertEqual(len(self.sent), 1)

    def test_dynamic_xdg_state_and_exact_expiry(self) -> None:
        with patch.dict('os.environ', XDG_STATE_HOME=str(self.path.parent)):
            monitor = AlertMonitor(self.sent.append)
            monitor(weekly(1, 10), self.config)
            self.assertTrue((self.path.parent / 'ai-usage-tracker' / 'alerts.json').is_file())
            monitor(weekly(3600, 10), self.config)
            monitor(weekly(3601, 10), self.config)
        self.assertEqual(len(self.sent), 2)
