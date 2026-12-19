import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from ai_usage_tracker.analytics import Analytics
from ai_usage_tracker.demo import demo_config
from ai_usage_tracker.monitoring import Quota, Window
from ai_usage_tracker.providers.codex import CodexSnapshot
from tests.test_analytics import NOW, STRIP, codex, router


@unittest.skipUnless(os.getenv('AI_USAGE_TRACKER_TEST_XVFB'), 'requires isolated GTK')
class DashboardTests(unittest.TestCase):
    def setUp(self) -> None:
        from ai_usage_tracker.ui.analytics import AnalyticsWindow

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

    def _session(self, remaining: int = 50) -> None:
        for i in range(4, -1, -1):
            quota = Quota(NOW - i * 900, 'sample', (Window(18000, remaining + i),))
            self.history.accept(CodexSnapshot(STRIP, quota=quota, resets=((1, NOW + 7200),), banked_resets=0))
        self.window.refresh(self.config)

    def test_stale_forecast_and_missing_window(self) -> None:
        h, w = self.history, self.window
        self._session()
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

    def test_invalidated_session_is_last_known_until_success_without_resets(self) -> None:
        h, w = self.history, self.window
        self._session(49)
        self.assertIn('credits: 0', w.banked.get_text())
        h.clock = lambda: NOW + 10
        h.invalidate('codex')
        w.refresh(self.config)
        w.show_all()
        for status in (w.codex_status, w.quota_status):
            self.assertIn('Stale', status.get_text())
        for widget in (w.bar_labels[0], w.allowance.values[0]):
            self.assertIn('Last known', widget.get_text())
            self.assertIn('49%', widget.get_text())
        self.assertFalse(w.bars[0].get_visible())
        self.assertTrue(w.quota_plot.chart._plot.runs)
        self.assertFalse(w.quota_plot.chart._plot.forecast)
        quota = Quota(NOW + 10, 'sample', (Window(18000, 0),))
        h.accept(CodexSnapshot(STRIP, quota=quota, resets=()))
        w.refresh(self.config)
        self.assertTrue(w.bars[0].get_visible())
        self.assertIn('0% left', w.bar_labels[0].get_text())
        self.assertNotIn('Stale', w.quota_status.get_text())

    def test_recent_disk_history_is_not_live(self) -> None:
        path = Path(self.enterContext(TemporaryDirectory())) / 'history.json'
        Analytics(path, clock=lambda: NOW).accept(codex())
        w = self.window
        w.history = Analytics(path, clock=lambda: NOW)
        w.refresh(self.config)
        self.assertIn('Last known', w.bar_labels[0].get_text())
        self.assertIn('0%', w.allowance.values[0].get_text())
        self.assertFalse(w.bars[1].get_visible())

    def test_equal_forecast_anchor_keeps_its_segment(self) -> None:
        from gi.repository import Gdk

        self._session()
        w = self.window
        w.tabs.set_current_page(2)
        chart = w.quota_plot.chart
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        for key in (Gdk.KEY_End, Gdk.KEY_Left):
            event.keyval = key
            chart.emit('key-press-event', event)
        anchor = chart.get_tooltip_text()
        self.assertIn('Forecast · 50%', anchor)
        w.refresh(self.config)
        self.assertEqual(chart.get_tooltip_text(), anchor)
        chart.emit('key-press-event', event)
        w.refresh(self.config)
        self.assertEqual(chart.get_tooltip_text(), anchor.removeprefix('Forecast · '))

    def test_stationary_pointer_tracks_moving_hour(self) -> None:
        from gi.repository import Gdk, Gtk

        w, h = self.window, self.history
        for i in range(5):
            h.accept(router(NOW - (4 - i) * 900, i))
        w.period.set_active(0)
        w.tabs.set_current_page(1)
        w.check_resize()
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        chart = w.router_plot.chart
        area = chart._area
        motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
        motion.x, motion.y = area.translate_coordinates(chart, int(area.get_allocated_width() * .375), 60)
        chart.emit('motion-notify-event', motion)
        before = chart.get_tooltip_text()
        self.assertIn(w._stamp(NOW - 2700), before)
        w.refresh(self.config)
        self.assertEqual(chart.get_tooltip_text(), before)
        h.clock = lambda: NOW + 900
        h.accept(router(NOW + 900, 5))
        w.refresh(self.config)
        after = chart.get_tooltip_text()
        chart.emit('motion-notify-event', motion)
        self.assertNotEqual(before, chart.get_tooltip_text())
        self.assertEqual(after, chart.get_tooltip_text())

    def test_narrow_rates_stay_on_one_line(self) -> None:
        from gi.repository import Gdk

        figures = self.window.account
        figures.display('$5.00', '$10.00/h', '$16.00/h')
        figures.show()
        rect = Gdk.Rectangle()
        rect.width, rect.height = 346, 64
        figures.size_allocate(rect)
        figures.size_allocate(rect)
        for widget in figures.values[1:]:
            self.assertEqual(widget.get_layout().get_line_count(), 2)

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
