"""Synthetic plot contract; no provider or history required."""

import os
import unittest
from itertools import groupby
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING or os.getenv('AI_USAGE_TRACKER_TEST_XVFB'):
    from ai_usage_tracker.ui.chart_plot import Series


class Mark(NamedTuple):
    start: float
    end: float
    value: float


class Plot(NamedTuple):
    metric: str
    runs: tuple[tuple[Mark, ...], ...]
    forecast: tuple[Mark, ...] = ()
    start: float = 0
    end: float = 3600
    covered_s: float = 0
    last_at: float | None = None


@unittest.skipUnless(os.getenv('AI_USAGE_TRACKER_TEST_XVFB'), 'requires isolated GTK')
class SeriesTests(unittest.TestCase):
    def test_dense_spend_sums_only_whole_contiguous_intervals(self):
        run = tuple(Mark(i, i+1, 1) for i in range(1200))
        series = Series(Plot('spend', (run[:601], run[602:900], run[900:])), 300)
        self.assertLess(len(series.marks), 80)
        self.assertEqual(sum(m.value for m in series.marks), 1199)
        self.assertTrue(all(m.end-m.start == m.value for m in series.marks))
        self.assertIn(900, [m.end for m in series.marks])
        self.assertEqual(series.low, 0)

    def test_negative_flat_balance_and_missing_time(self):
        series = Series(Plot('balance', ((Mark(0, 0, -2),), (Mark(2700, 2700, -2),))), 400)
        self.assertLess(series.low, -2)
        self.assertGreater(series.high, -2)
        self.assertIsNone(series.hit(200))
        self.assertEqual(series.hit(300), 1)

    def test_forecast_extends_scale_without_rescaling_quota(self):
        series = Series(Plot('weekly', ((Mark(3600, 3600, 48),),),
                             (Mark(3600, 3600, 48), Mark(7200, 7200, 32))), 400)
        self.assertEqual((series.low, series.high), (0, 100))
        self.assertAlmostEqual(series.x(3600), 200, delta=1)
        self.assertEqual(series.hit(399), len(series.marks)-1)

    def test_forecast_dashes_and_dark_contrast(self):
        series = Series(Plot('session', ((Mark(3600, 3600, 50),),),
                             (Mark(3600, 3600, 50), Mark(7200, 7200, 50))), 401)
        light = series.render(120, False)
        dark = series.render(120, True)
        for image in (light, dark):
            self.assertEqual(image.getpixel((202, 60))[3], 255)
            self.assertLess(image.getpixel((208, 60))[3], 100)
        self.assertGreater(dark.getpixel((202, 60))[0], light.getpixel((202, 60))[0])

    def test_close_runs_select_correct_point(self):
        series = Series(Plot('balance', ((Mark(0, 0, 5),), (Mark(20, 20, 8),))), 361)
        self.assertEqual(series.hit(2), 1)


@unittest.skipUnless(os.getenv('AI_USAGE_TRACKER_TEST_XVFB'), 'requires isolated GTK')
class ChartTests(unittest.TestCase):
    def setUp(self):
        from ai_usage_tracker.ui.chart import Chart, Gtk
        self.window = Gtk.OffscreenWindow()
        self.addCleanup(self.window.destroy)
        self.chart = Chart()
        self.window.add(self.chart)

    def show(self, plot, width=320):
        from ai_usage_tracker.ui.chart import Gtk
        self.window.set_default_size(width, 200)
        self.chart.set_plot(plot, 'T{:g}'.format, '${:.2f}'.format)
        self.window.show_all()
        while Gtk.events_pending():
            Gtk.main_iteration()
        self.assertEqual(self.window.get_pixbuf().get_width(), width)

    def test_hover_and_keys_share_interval_and_clear_on_refresh(self):
        from ai_usage_tracker.ui.chart import Gdk
        self.show(Plot('spend', ((Mark(0, 900, 2), Mark(900, 1800, 3)),)))
        motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
        motion.x, motion.y = self.chart._area.translate_coordinates(self.chart, 30, 40)
        self.chart.emit('motion-notify-event', motion)
        text = self.chart.get_tooltip_text()
        self.assertEqual(text, '$2.00 · T0 – T900')
        key = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        key.keyval = Gdk.KEY_Right
        self.chart.emit('key-press-event', key)
        self.assertIn('$3.00', self.chart.get_accessible().get_description())
        key.keyval = Gdk.KEY_Left
        self.chart.emit('key-press-event', key)
        self.assertEqual(self.chart._readout.get_text(), text)
        self.chart.set_plot(Plot('weekly', ()), str, str)
        self.assertIsNone(self.chart.get_tooltip_text())
        self.assertIn('No readings', self.chart._readout.get_text())

    def test_rendered_lines_leave_gap_blank(self):
        self.show(Plot('burn', ((Mark(0, 900, 1),), (Mark(2700, 3600, 2),))), 900)
        image = self.chart._image.get_pixbuf()
        pixels = image.get_pixels()
        def opaque(x):
            return max(pixels[4*x+3::image.get_rowstride()])
        self.assertGreater(opaque(90), 200)
        self.assertLess(opaque(image.get_width()//2), 100)

    def _check_spend_columns(self) -> None:
        from ai_usage_tracker.ui.chart import Gdk
        chart = self.chart
        series = chart._series
        assert series is not None
        baseline = chart._base.getchannel('A').crop(
            (0, series.bottom, series.width, series.bottom + 1)).tobytes()
        bars = [list(xs) for painted, xs in groupby(range(series.width),
                key=lambda x: baseline[x] == 255) if painted]
        self.assertEqual(len(bars), series.count)
        key = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        expected = {}
        for i, columns in enumerate(bars):
            key.keyval = Gdk.KEY_Right if i else Gdk.KEY_Home
            chart.emit('key-press-event', key)
            expected.update(dict.fromkeys(columns, chart._readout.get_text()))

        motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)

        def hover(x: int) -> str | None:
            motion.x, motion.y = chart._area.translate_coordinates(chart, x, series.bottom)
            chart.emit('motion-notify-event', motion)
            return chart.get_tooltip_text()

        wrong = [x for x, text in expected.items() if hover(x) != text]
        self.assertEqual(len(wrong), 0, f'{len(bars)} bars; first mismatches: {wrong[:5]}')
        gap = (series.runs[0][-1].end + series.runs[1][0].start) / 2
        self.assertIsNone(hover(round(series.x(gap))))

    def _dense_spend(self, width: int) -> None:
        run = tuple(Mark(i * 900, (i + 1) * 900, (i % 137 + 1) / 100) for i in range(2880))
        self.show(Plot('spend', (run[:1200], run[1440:]), end=2592000), width)
        self._check_spend_columns()
        span = self.chart._area.get_allocated_width() - 1
        exact = ((Mark(0, 5, 1), Mark(5, 10, 0)), (Mark(14, 19, 2),))
        self.chart.set_plot(Plot('spend', exact, end=span), str, '${:.2f}'.format)
        self._check_spend_columns()

    def test_narrow_spend_hover_matches_keyboard(self):
        self._dense_spend(320)

    def test_full_spend_hover_matches_keyboard(self):
        self._dense_spend(900)

    def _shared_column(self, width: int) -> None:
        from ai_usage_tracker.ui.chart import Gdk, Gtk
        chart = self.chart
        self.window.set_default_size(width, 230)
        key = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
        chart.set_plot(Plot('spend', ((Mark(0, 900, 8),),), end=2592000), str, '${:.2f}'.format)
        self.window.show_all()
        while Gtk.events_pending():
            Gtk.main_iteration()
        series = chart._series
        assert series is not None
        start = next(t for t in range(907200, 1000000, 900)
                     if round(series.x(t)) == round(series.x(t + 2700)))
        x = round(series.x(start))
        for first, last in ((8, 0), (0, 8), (8, 3), (3, 8)):
            runs = ((Mark(start, start + 900, first),), (Mark(start + 2700, start + 3600, last),))
            chart.set_plot(Plot('spend', runs, end=2592000), str, '${:.2f}'.format)
            labels = [f'${m.value:.2f} · {m.start} – {m.end}' for (m,) in runs]
            for keyval, text in zip((Gdk.KEY_Home, Gdk.KEY_End), labels):
                key.keyval = keyval
                chart.emit('key-press-event', key)
                self.assertEqual(chart._readout.get_text(), text)
            for y, index in ((30, int(last > first)), (series.bottom, 1)):
                with self.subTest(width=width, heights=(first, last), y=y):
                    self.assertEqual(chart._base.getpixel((x, y))[3], 255)
                    motion.x, motion.y = chart._area.translate_coordinates(chart, x, y)
                    chart.emit('motion-notify-event', motion)
                    self.assertEqual(chart.get_tooltip_text(), labels[index])

    def test_narrow_shared_column(self):
        self._shared_column(320)

    def test_full_shared_column(self):
        self._shared_column(900)
