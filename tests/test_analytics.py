import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from ai_usage_tracker.analytics import Analytics, buckets, projected_day
from ai_usage_tracker.config import default_config
from ai_usage_tracker.contracts import Snapshot, StripValue
from ai_usage_tracker.demo import SampleCodex, SampleOpenRouter, demo_config
from ai_usage_tracker.monitoring import Quota, Window
from ai_usage_tracker.providers.codex import CodexSnapshot
from ai_usage_tracker.providers.openrouter import ACTIVITY, DASHBOARD, OpenRouterSnapshot, OpenRouterUsage

NOW = 1800000000
STRIP = StripValue('private', 'private')


def router(at: int, spent: int, key: str = 'private') -> OpenRouterSnapshot:
    usage = OpenRouterUsage(balance=Decimal(100 - spent), total_usage=Decimal(spent),
                            key_remaining=Decimal(5), key_limit=Decimal(10), key_usage=None,
                            key_daily=Decimal(0), key_weekly=None, key_monthly=None,
                            key_id=key, fetched_at=at)
    return OpenRouterSnapshot(STRIP, usage=usage)


def codex() -> CodexSnapshot:
    quota = Quota(NOW, 'private', (Window(18000, 0), Window(604800, 74)))
    return CodexSnapshot(STRIP, quota=quota, resets=())


class AnalyticsTests(unittest.TestCase):
    def setUp(self) -> None:
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / 'history.json'
        self.history = Analytics(self.path, clock=lambda: NOW)

    def test_private_restart(self) -> None:
        self.history.accept(router(NOW, 5))
        self.history.accept(codex())
        other = Analytics(self.path, clock=lambda: NOW)
        self.assertEqual(other.router, self.history.router)
        self.assertEqual(other.codex, self.history.codex)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('private', self.path.read_text())

    def test_demo_and_generic_snapshots_never_write(self) -> None:
        self.history.accept(Snapshot(STRIP))
        demo = Analytics(self.path, demo=True, clock=lambda: NOW)
        demo.accept(codex())
        self.assertFalse(self.path.exists())

    def test_reset_scope_and_replay(self) -> None:
        for offset, total, key in [(5000, 2, 'a'), (3000, 3, 'b'), (1000, 1, 'b'), (2000, 8, 'b')]:
            self.history.accept(router(NOW - offset, total, key))
        self.assertEqual([p.total for p in self.history.router], [1])

    def test_bounded_and_missing(self) -> None:
        h = Analytics(demo=True, clock=lambda: NOW)
        for age in range(3000, -1, -1):
            h.accept(router(NOW - age * 900, 0))
        self.assertLessEqual(len(h.router), 2881)
        self.assertEqual(buckets([(NOW, 0)], NOW, 24), [None] * 23 + [0])
        self.assertEqual(len(buckets([], NOW, 720)), 30)

    def test_projection_requires_recent_continuous_spending(self) -> None:
        h = Analytics(demo=True, clock=lambda: NOW)
        for hour in range(7):
            h.accept(router(NOW - (6-hour)*3600, hour))
        self.assertEqual(projected_day(h.router, NOW), 24)
        self.assertIsNone(projected_day(h.router[1:], NOW))
        self.assertIsNone(projected_day(h.router, NOW + 7200))
        self.assertIsNone(projected_day(h.router[:2] + h.router[4:], NOW))

    def test_bad_cache_and_failed_save(self) -> None:
        self.path.write_text('{"router": [true]}')
        h = Analytics(self.path, clock=lambda: NOW)
        self.assertTrue(h.warning)
        self.path.unlink()
        self.path.mkdir()
        h.accept(codex())
        self.assertTrue(h.warning)
        self.assertEqual(h.codex[-1].weekly, 74)

    def test_demo_ignores_real_cache(self) -> None:
        self.history.accept(router(NOW, 1))
        original = self.path.read_bytes()
        demo = Analytics(self.path, demo=True, clock=lambda: NOW)
        demo.accept(codex())
        self.assertEqual(demo.router, [])
        self.assertEqual(self.path.read_bytes(), original)

    def test_demo_accepts_sample_providers_only_in_memory(self) -> None:
        demo = Analytics(self.path, demo=True, clock=lambda: NOW)
        prefs = demo_config()['providers']
        balance = SampleOpenRouter().poll(prefs['openrouter'])
        demo.accept(balance)
        self.history.accept(balance)
        self.assertEqual([p.balance for p in demo.router], [42.75])
        self.assertFalse(self.history.router)
        for metric, expected in [('weekly', (None, 74)), ('session', (38, None))]:
            prefs['codex']['metric'] = metric
            demo.accept(SampleCodex().poll(prefs['codex']))
            self.assertEqual(demo.codex[-1][1:], expected)
        self.assertFalse(self.path.exists())

    @unittest.skipUnless(os.getenv('AI_USAGE_TRACKER_TEST_XVFB'), 'requires isolated GTK')
    def test_reset_labels_follow_window_order_and_missing_reset(self) -> None:
        from ai_usage_tracker.ui.analytics import AnalyticsWindow, Gtk
        config = demo_config()
        window = AnalyticsWindow(self.history, config, self.fail)
        self.addCleanup(window.destroy)
        weekly, session = NOW + 86400, NOW + 3600
        for at, resets, expected in [
            (NOW - 1, ((1, weekly), (3, session)), {'Weekly': weekly, 'Session': session}),
            (NOW, ((2, session),), {'Session': session}),
        ]:
            quota = Quota(at, 'sample', (Window(604800, 74), Window(18000, 38)))
            self.history.accept(CodexSnapshot(STRIP, quota=quota, resets=resets))
            window.refresh(config)
            labels = [w.get_text() for w in window.pages[2].get_children() if isinstance(w, Gtk.Label)]
            self.assertCountEqual([s for s in labels if 'resets' in s.lower()],
                                  [f'{name} resets · {window._stamp(t)}' for name, t in expected.items()])

    def test_scope_switch_without_counter_reset(self) -> None:
        self.history.accept(router(NOW - 1800, 1, 'first'))
        self.history.accept(router(NOW, 2, 'second'))
        self.assertEqual([p.total for p in self.history.router], [2])

    def test_future_and_expired_samples_do_not_write(self) -> None:
        for at in (NOW + 1, NOW - 30 * 86400 - 1):
            self.history.accept(router(at, 1))
        self.assertFalse(self.path.exists())

    @unittest.skipUnless(os.getenv('AI_USAGE_TRACKER_TEST_XVFB'), 'requires isolated GTK')
    def test_window_ranges_and_links(self) -> None:
        from ai_usage_tracker.ui.analytics import AnalyticsWindow, Gtk
        opened: list[str] = []
        config = default_config()
        config['general'].update(timezone='America/New_York', time_format='12h')
        config['providers']['openrouter']['enabled'] = True
        config['providers']['codex']['enabled'] = True
        window = AnalyticsWindow(self.history, config, opened.append)
        self.addCleanup(window.destroy)
        window.show_all()
        self.history.accept(router(NOW, 2))
        self.history.accept(codex())
        window.refresh(config)
        self.assertEqual(window.tabs.get_n_pages(), 3)
        router_widgets = window.pages[1].get_children()
        self.assertIn('Last provider reading · Jan 15 Fri 3:00 AM',
                      [w.get_text() for w in router_widgets if isinstance(w, Gtk.Label)])
        chart = window.router_plot.chart
        self.assertEqual(chart._times[0].get_text(), 'Jan 14 Thu 3:00 AM')
        self.assertIn('No readings', chart.get_accessible().get_description())
        bars = [child.get_fraction() for child in window.pages[0].get_children()
                if isinstance(child, Gtk.ProgressBar)]
        self.assertEqual(bars, [0, 0.74])
        self.assertEqual(window.hours, 24)
        for index, hours in enumerate((1, 6, 24, 168, 720)):
            window.tabs.set_current_page(index % 3)
            window.period.set_active(index)
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            for view in (window.overview_plot, window.router_plot, window.quota_plot):
                plot = view.chart._plot
                self.assertEqual((plot.start, plot.end), (NOW - hours * 3600, NOW))
        self.assertEqual(opened, [])
        for button in window.links:
            button.clicked()
        self.assertEqual(opened, [DASHBOARD.url, ACTIVITY.url])
