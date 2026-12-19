import json
import tempfile
import unittest
from pathlib import Path

from ai_usage_tracker.analytics import Allowance, Analytics, Spend
from ai_usage_tracker.analytics.metrics import build_plot, quota_summary, router_summary
from ai_usage_tracker.analytics.models import Mark
from ai_usage_tracker.monitoring import Quota, Window
from ai_usage_tracker.providers.codex import CodexSnapshot
from tests.test_analytics import NOW, STRIP, router


def reading(at: int, value: int, reset: int = NOW + 7200, *, scope: str = 'sample',
            duration: int = 18000) -> CodexSnapshot:
    quota = Quota(at, scope, (Window(duration, value),))
    return CodexSnapshot(STRIP, quota=quota, resets=((1, reset),), banked_resets=0)


class MetricsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.h = Analytics(demo=True, clock=lambda: NOW + 1800)

    def test_whole_pairs_weighted_rate_and_peak(self) -> None:
        self.h.router = [Spend(NOW + t, n, 10 - n) for t, n in
                         [(-3601, 0), (-3000, 1), (-2400, 3), (-1200, 4), (1, 5)]]
        plot = build_plot(self.h, 'burn', 1, now=NOW)
        self.assertEqual(plot.runs, ((Mark(NOW-3000, NOW-2400, 12), Mark(NOW-2400, NOW-1200, 3)),))
        self.assertEqual((plot.covered_s, plot.last_at), (1800, NOW-1200))
        s = router_summary(self.h, 1, now=NOW)
        self.assertEqual((s.spend, s.average, s.peak), (3, 6, 12))

    def test_adjustment_gap_reversal_and_missing(self) -> None:
        self.h.router = [Spend(NOW+i*900, n, b) for i, n, b in
                         [(-7, 0, 10), (-6, 1, 9), (-5, 3, 12), (-4, 4, 11),
                          (-2, 5, 10), (-1, 4, 11), (0, None, 10)]]
        plot = build_plot(self.h, 'spend', 6, now=NOW)
        self.assertEqual([[m.value for m in r] for r in plot.runs], [[1], [1]])
        self.assertEqual(build_plot(self.h, 'balance', 6, now=NOW).covered_s, 1800)
        self.assertIsNone(router_summary(self.h, 1, now=NOW).spend)

    def test_comparison_requires_both_periods_and_positive_denominator(self) -> None:
        for prior in (0, 1):
            self.h.router = [Spend(NOW+i*900, n, 20-n) for i in range(-8, 1)
                             for n in [prior*min(i+8, 4) + 2*max(i+4, 0)]]
            s = router_summary(self.h, 1, now=NOW)
            self.assertEqual(s.prior_spend, prior*4)
            self.assertEqual(s.change_pct, 100 if prior else None)
        for index in (0, -1):
            point = self.h.router.pop(index)
            self.assertIsNone(router_summary(self.h, 1, now=NOW).prior_spend)
            self.h.router.insert(0 if index == 0 else len(self.h.router), point)

    def test_router_live_continuity_and_failure(self) -> None:
        for i in range(25):
            self.h.accept(router(NOW+(i-24)*900, i))
        s = router_summary(self.h, 1, now=NOW+900)
        self.assertEqual((s.daily, s.runway_h, s.evidence_s), (96, 19, 21600))
        for at in (NOW-1, NOW+901):
            self.assertIsNone(router_summary(self.h, 24, now=at).daily)
        self.h.invalidate('openrouter')
        self.assertIsNone(router_summary(self.h, 24, now=NOW).daily)
        self.h.accept(router(NOW+30, 25))
        self.assertIsNone(router_summary(self.h, 24, now=NOW+30).daily)

    def test_router_sparse_or_flat(self) -> None:
        for step in (900, 3600):
            h = Analytics(demo=True, clock=lambda: NOW)
            for i in range(25):
                h.accept(router(NOW+(i-24)*step, i if step == 3600 else 0))
            s = router_summary(h, 24, now=NOW)
            self.assertIsNone(s.daily)
            self.assertEqual(s.spend, None if step == 3600 else 0)

    def test_partial_windows_and_increase_split(self) -> None:
        self.h.codex = [Allowance(NOW+i*900, n, 0) for i, n in enumerate([1, None, 2, 3, 0], -4)]
        self.assertEqual(build_plot(self.h, 'weekly', 1, now=NOW).covered_s, 3600)
        p = build_plot(self.h, 'session', 1, now=NOW)
        self.assertEqual([len(r) for r in p.runs], [1, 1, 2])
        self.assertEqual(p.covered_s, 900)
        self.assertFalse(p.forecast)

    def test_forecast_limits_and_sustainable_rate(self) -> None:
        for reset, left, horizon in [(7200, 8, 3600), (600, 8, 600), (7200, 1, 900)]:
            h = Analytics(demo=True, clock=lambda: NOW)
            for i in range(-4, 1):
                h.accept(reading(NOW+i*900, left-i, NOW+reset))
            p = build_plot(h, 'session', 1, now=NOW)
            self.assertEqual(p.end, NOW)
            self.assertEqual(p.forecast[-1], Mark(NOW+horizon, NOW+horizon, left-horizon/900))
            s = quota_summary(h, 'session', now=NOW)
            self.assertEqual((s.observed, s.sustainable), (4, left*3600/reset))
            self.assertEqual(h.banked_resets, 0)
            for at in (NOW-1, NOW+901, NOW+reset):
                self.assertFalse(build_plot(h, 'session', 6, now=at).forecast)

    def test_reset_provenance_restarts_even_with_same_slot_replacement(self) -> None:
        for event in (reading(NOW+1, 15), reading(NOW+1, 9, NOW+500),
                      reading(NOW+1, 9, 0), reading(NOW+1, 9, duration=604800),
                      reading(NOW+1, 9, scope='other'), None):
            h = Analytics(demo=True, clock=lambda: NOW+10)
            for i in range(-4, 1):
                h.accept(reading(NOW+i*900, 10-i))
            if event is None:
                h.invalidate('codex')
                self.assertIsNone(h.banked_resets)
            else:
                h.accept(event)
            h.accept(reading(NOW+10, 8))
            self.assertFalse(build_plot(h, 'session', 6, now=NOW+10).forecast)

    def test_weekly_threshold(self) -> None:
        for i in range(-96, 1):
            self.h.accept(reading(NOW+i*900, 3-i, duration=604800))
            self.assertEqual(bool(build_plot(self.h, 'weekly', 24, now=NOW+i*900).forecast), i == 0)

    def test_elapsed_projection_and_impossible_reset(self) -> None:
        for i in range(-4, 1):
            self.h.accept(reading(NOW+i*900, 1-i*2))
        self.assertFalse(quota_summary(self.h, 'session', now=NOW+450).forecast)
        self.h.accept(reading(NOW+1, 1, NOW+18002))
        self.assertIsNone(quota_summary(self.h, 'session', now=NOW+2).sustainable)

    def test_gap_and_adjustment_suppress_daily_even_with_enough_points(self) -> None:
        for i in range(30):
            self.h.accept(router(NOW+(i-29)*900, i))
        original = self.h.router.pop(2)
        self.assertIsNone(router_summary(self.h, 24, now=NOW).daily)
        self.h.router.insert(2, original._replace(balance=120))
        self.assertIsNone(router_summary(self.h, 24, now=NOW).daily)

    def test_nonpositive_balance_has_no_runway(self) -> None:
        for i in range(25):
            self.h.accept(router(NOW+(i-24)*900, 76+i))
        s = router_summary(self.h, 720, now=NOW)
        self.assertEqual(s.daily, 96)
        self.assertIsNone(s.runway_h)
        self.assertIsNone(s.prior_spend)

    def test_no_forecast_without_identified_decreases(self) -> None:
        for scope, values in [('codex-unidentified', range(10, 5, -1)), ('sample', [10, 10, 8, 8, 6])]:
            h = Analytics(demo=True, clock=lambda: NOW)
            for i, n in enumerate(values, -4):
                h.accept(reading(NOW+i*900, n, scope=scope))
            self.assertFalse(build_plot(h, 'session', 1, now=NOW).forecast)

    def test_reload_has_no_reset_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/'history.json'
            h = Analytics(path, clock=lambda: NOW)
            for i in range(-4, 1):
                h.accept(reading(NOW+i*900, 10-i))
            data = json.loads(path.read_text())
            self.assertEqual(set(data), {'keys', 'router', 'codex'})
            self.assertEqual(data['codex'][-1], [NOW, 10, None])
            other = Analytics(path, clock=lambda: NOW+30)
            other.accept(reading(NOW+30, 9))
            self.assertFalse(build_plot(other, 'session', 6, now=NOW+30).forecast)
