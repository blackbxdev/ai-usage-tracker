"""Synthetic plot contract; no provider or history required."""

import os
import unittest
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING or os.getenv('BURNSTRIP_TEST_XVFB'):
    from burnstrip.ui.chart_plot import Series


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


@unittest.skipUnless(os.getenv('BURNSTRIP_TEST_XVFB'), 'requires isolated GTK')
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


@unittest.skipUnless(os.getenv('BURNSTRIP_TEST_XVFB'), 'requires isolated GTK')
class ChartTests(unittest.TestCase):
    def setUp(self):
        from burnstrip.ui.chart import Chart, Gtk
        self.window = Gtk.OffscreenWindow()
        self.addCleanup(self.window.destroy)
        self.chart = Chart()
        self.window.add(self.chart)

    def show(self, plot, width=320):
        from burnstrip.ui.chart import Gtk
        self.window.set_default_size(width, 200)
        self.chart.set_plot(plot, 'T{:g}'.format, '${:.2f}'.format)
        self.window.show_all()
        while Gtk.events_pending():
            Gtk.main_iteration()
        self.assertEqual(self.window.get_pixbuf().get_width(), width)

    def test_hover_and_keys_share_interval_and_clear_on_refresh(self):
        from burnstrip.ui.chart import Gdk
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
