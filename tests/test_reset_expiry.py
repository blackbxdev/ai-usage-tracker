import os
import unittest
from unittest.mock import Mock, patch

from ai_usage_tracker.monitoring import Quota, Window
from ai_usage_tracker.providers.codex import CodexSnapshot
from tests.test_analytics import NOW, STRIP, router


@unittest.skipUnless(os.getenv('AI_USAGE_TRACKER_TEST_XVFB'), 'requires isolated GTK')
class ResetExpiryTests(unittest.TestCase):
    def setUp(self) -> None:
        from ai_usage_tracker.app import Runtime

        self.app = Runtime(demo=True)
        self.addCleanup(self.app.window.destroy)
        self.app.current['general'].update(timezone='America/New_York', time_format='12h')
        self.idle = self.enterContext(patch.object(self.app.scheduler, 'tick'))
        self.now = NOW
        self.history = self.app.analytics
        self.history.clock = lambda: self.now

    @property
    def window(self):
        window = self.app.analytics_window
        assert window is not None
        return window

    def seed(self, session: int = 120, weekly: int = 86400, left: float = 20) -> None:
        for i in range(4, -1, -1):
            quota = Quota(NOW - i * 900, 'sample', (Window(18000, left + i), Window(604800, 70)))
            resets = ((1, NOW + session), (3, NOW + weekly))
            self.history.accept(CodexSnapshot(STRIP, quota=quota, resets=resets, banked_resets=0))
        self.app.open_analytics()
        self.window.tabs.set_current_page(2)

    def tick(self, elapsed: float) -> None:
        self.now = NOW + elapsed
        self.assertTrue(self.app._tick())

    def check_expired_session(self) -> None:
        w = self.window
        self.assertNotIn('Resets in', w.bar_labels[0].get_text())
        self.assertNotIn('Dashed forecast', w.forecast.get_text())
        plot = w.quota_plot.chart._plot
        assert plot is not None
        self.assertFalse(plot.forecast)
        self.assertTrue(plot.runs)
        self.assertIn('Last known', w.allowance.values[0].get_text())
        self.assertIn('Last known: 20%', w.bar_labels[0].get_text())
        self.assertFalse(w.bars[0].get_visible())
        self.assertFalse(w.reset_labels[0].get_visible())
        self.assertTrue(w.bars[1].get_visible())
        self.assertIn('70% left', w.bar_labels[1].get_text())
        self.assertIn('credits: 0', w.credits.get_text())

    def test_idle_tick_after_reset(self) -> None:
        self.seed()
        self.assertIn('Resets in 2m', self.window.bar_labels[0].get_text())
        self.assertIn('19.9% at Jan 15 Fri 3:02 AM', self.window.forecast.get_text())
        self.tick(121)
        self.check_expired_session()
        self.idle.assert_called_once_with()

    def test_explicit_refresh_after_reset(self) -> None:
        self.seed()
        self.now += 121
        self.window.refresh(self.app.current)
        self.check_expired_session()

    def test_countdown_boundary_and_recovery_without_reset_metadata(self) -> None:
        self.seed()
        w = self.window
        self.tick(60)
        self.assertIn('Resets in 1m', w.bar_labels[0].get_text())
        self.tick(61)
        self.assertIn('Resets in <1m', w.bar_labels[0].get_text())
        self.tick(119)
        self.assertTrue(w.bars[0].get_visible())
        self.tick(120)
        self.check_expired_session()
        self.now += 1
        quota = Quota(self.now, 'sample', (Window(18000, 0), Window(604800, 69)))
        self.history.accept(CodexSnapshot(STRIP, quota=quota, resets=()))
        w.refresh(self.app.current)
        self.assertTrue(w.bars[0].get_visible())
        self.assertIn('0% left', w.bar_labels[0].get_text())
        self.assertFalse(w.reset_labels[0].get_visible())

    def test_weekly_expires_independently(self) -> None:
        self.seed(session=3600, weekly=37)
        w = self.window
        w.quota_switch[1].clicked()
        self.tick(36)
        self.assertTrue(w.bars[1].get_visible())
        self.tick(37)
        self.assertFalse(w.bars[1].get_visible())
        self.assertIn('Last known', w.allowance.values[0].get_text())
        self.assertTrue(w.bars[0].get_visible())
        self.assertTrue(w.reset_labels[0].get_visible())

    def test_forecast_ends_before_reset_without_per_second_replots(self) -> None:
        self.seed(session=3600, left=0.25)
        w = self.window
        plot = w.quota_plot.chart._plot
        assert plot is not None
        self.assertEqual(plot.forecast[-1].end, NOW + 225)
        self.tick(185)
        prior = w.quota_plot.chart._plot
        for second in range(186, 225):
            self.tick(second)
            self.assertIs(w.quota_plot.chart._plot, prior)
        self.tick(225)
        self.assertNotIn('Dashed forecast', w.forecast.get_text())
        self.assertTrue(w.bars[0].get_visible())

    def test_freshness_boundary_on_both_providers(self) -> None:
        self.history.accept(router(NOW, 1))
        self.seed(session=3600)
        w = self.window
        self.tick(900)
        self.assertTrue(w.bars[0].get_visible())
        self.assertTrue(w.key_bar.get_visible())
        self.tick(901)
        self.assertIn('Stale', w.codex_status.get_text())
        self.assertIn('Stale', w.router_status.get_text())
        self.assertFalse(w.bars[0].get_visible())
        self.assertFalse(w.key_bar.get_visible())

    def test_closed_dashboard_does_not_tick_and_reopens_expired(self) -> None:
        self.seed()
        self.window.destroy()
        self.assertIsNone(self.app.analytics_window)
        clock = Mock(return_value=NOW + 121)
        self.history.clock = clock
        self.tick(121)
        clock.assert_not_called()
        self.app.open_analytics()
        self.check_expired_session()
