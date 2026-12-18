import os
import unittest
from unittest.mock import Mock

from burnstrip.analytics import Allowance, Analytics
from burnstrip.demo import demo_config
from tests.test_analytics import NOW, router


@unittest.skipUnless(os.getenv('BURNSTRIP_TEST_XVFB'), 'requires isolated GTK')
class DashboardTests(unittest.TestCase):
    def setUp(self) -> None:
        from burnstrip.ui.analytics import AnalyticsWindow

        self.config = demo_config()
        self.history = Analytics(demo=True, clock=lambda: NOW)
        self.window = AnalyticsWindow(self.history, self.config, self.fail)
        self.addCleanup(self.window.destroy)
        self.window.show_all()

    def test_refresh_preserves_keyboard_reading_and_range(self) -> None:
        from gi.repository import Gdk

        w = self.window
        for i in range(5):
            self.history.accept(router(NOW - (4 - i) * 900, i))
        w.refresh(self.config)
        w.tabs.set_current_page(1)
        w.period.set_active(0)
        w.router_switch[2].clicked()
        chart = w.router_plot.chart
        chart.grab_focus()
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval = Gdk.KEY_Home
        chart.emit('key-press-event', event)
        reading = chart.get_tooltip_text()
        self.assertIn('$4.00/h', reading)
        clock = Mock(return_value=NOW)
        self.history.clock = clock
        w.refresh(self.config)
        clock.assert_called_once_with()
        self.assertEqual((w.tabs.get_current_page(), w.hours, chart._plot.metric), (1, 1, 'burn'))
        self.assertEqual(chart.get_tooltip_text(), reading)
        self.assertIs(w.get_focus(), chart)

    def test_missing_interval_is_not_key_usage_or_zero(self) -> None:
        w = self.window
        self.assertFalse(w.router_plot.get_visible())
        for age, spent in [(3600, 1), (900, 9), (0, 10)]:
            self.history.accept(router(NOW - age, spent))
        w.period.set_active(0)
        self.assertEqual(w.router_plot.coverage.get_text(), '25% coverage')
        self.assertIn('$1.00', w.spending.values[1].get_text())
        self.assertIn('Day $0.00', w.key.get_text())
        self.assertIn('unavailable', w.runway.get_text())
        w.router_switch[1].clicked()
        self.assertEqual(len(w.router_plot.chart._plot.runs), 2)
        self.assertEqual(w.overview_plot.chart._plot.metric, 'spend')
        for button in w.links:
            self.assertTrue(button.is_ancestor(w.pages[1]))
            button.clicked()

    def test_stale_forecast_and_missing_window(self) -> None:
        h, w = self.history, self.window
        h.codex = [Allowance(NOW - i * 900, 50 + i, None) for i in range(4, -1, -1)]
        h.resets[18000] = NOW + 7200
        h.reset_since[18000] = NOW - 3600
        h.banked_resets = 0
        w.refresh(self.config)
        self.assertIn('46%', w.forecast.get_text())
        self.assertIn(w._stamp(NOW + 3600), w.forecast.get_text())
        self.assertIn('25 pts', w.allowance.values[2].get_text())
        w.quota_switch[1].clicked()
        self.assertFalse(w.quota_plot.chart._plot.runs)
        self.assertFalse(w.bars[1].get_visible())
        w.quota_switch[0].clicked()
        h.clock = lambda: NOW + 901
        w.refresh(self.config)
        self.assertIn('Stale', w.quota_status.get_text())
        self.assertFalse(w.quota_plot.chart._plot.forecast)
        self.assertIn('unavailable', w.credits.get_text())
        self.assertFalse(w.reset_labels[0].get_visible())

    def test_disable_survives_show_all(self) -> None:
        w = self.window
        self.history.accept(router(NOW, 0))
        w.refresh(self.config)
        self.config['providers']['openrouter']['enabled'] = False
        w.refresh(self.config)
        w.show_all()
        self.assertFalse(w.router_plot.get_visible())
        self.assertFalse(w.key.get_visible())
        self.assertIsNone(w.balance.get_tooltip_text())
