import json
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from ai_usage_tracker.analytics import Analytics, projected_day
from ai_usage_tracker.analytics.metrics import build_plot, router_summary
from tests.test_analytics import NOW, router


class AdjustmentTests(unittest.TestCase):
    def setUp(self) -> None:
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / 'history.json'
        self.now = NOW + 60
        self.history = Analytics(self.path, clock=lambda: self.now)
        for i in range(24):
            self.history.accept(router(NOW + (i - 24) * 900, i))
        poll = router(NOW, 24)
        self.history.accept(replace(poll, usage=replace(poll.usage, balance=Decimal(86))))
        self.assertIsNone(router_summary(self.history, 24, now=NOW).daily)
        self.history.accept(router(self.now, 25))

    def test_reverted_credits_leave_a_gap(self) -> None:
        for metric in ('spend', 'burn', 'balance'):
            with self.subTest(metric=metric):
                plot = build_plot(self.history, metric, 24, now=self.now)
                self.assertEqual(plot.covered_s, 23 * 900)
                self.assertEqual([len(run) for run in plot.runs], [24, 1] if metric == 'balance' else [23])
                self.assertEqual(plot.runs[0][-1].end, NOW - 900)

    def test_reverted_credits_restart_forecast_evidence(self) -> None:
        summary = router_summary(self.history, 24, now=self.now)
        self.assertEqual((summary.daily, summary.runway_h, summary.spend), (None, None, 23))
        self.assertIsNone(projected_day(self.history.router, self.now))

    def test_restart_in_adjusted_slot_keeps_reverted_baseline(self) -> None:
        h = Analytics(self.path, clock=lambda: self.now)
        self.now += 900
        h.accept(router(self.now, 26))
        plot = build_plot(h, 'spend', 24, now=self.now)
        self.assertEqual([len(run) for run in plot.runs], [23, 1])
        self.assertEqual(plot.runs[-1][0].value, 1)

    def test_adjustment_after_regular_poll_survives_further_replacements(self) -> None:
        self.now += 900
        self.history.accept(router(self.now, 26))
        poll = router(self.now + 30, 27)
        self.now += 90
        self.history.accept(replace(poll, usage=replace(poll.usage, balance=Decimal(83))))
        self.history.accept(router(self.now - 30, 28))
        self.history.accept(router(self.now, 29))
        for history in (self.history, Analytics(self.path, clock=lambda: self.now)):
            self.assertEqual(build_plot(history, 'balance', 24, now=self.now).covered_s, 23 * 900)

    def test_invalid_break_mask_rejects_cache(self) -> None:
        data = json.loads(self.path.read_text())
        for flags in ('1', 'x' * len(data['router']), None):
            data['router_breaks'] = flags
            self.path.write_text(json.dumps(data))
            h = Analytics(self.path, clock=lambda: self.now)
            self.assertTrue(h.warning)
            self.assertFalse(h.router)

    def test_recovery_after_reload_uses_only_new_intervals(self) -> None:
        self.now += 900
        self.history.accept(router(self.now, 26))
        data = json.loads(self.path.read_text())
        self.assertTrue(all(len(row) == 3 for row in data['router']))
        self.assertEqual(data['router'][-2], [NOW + 60, 25, 75])
        h = Analytics(self.path, clock=lambda: self.now)
        plot = build_plot(h, 'spend', 24, now=self.now)
        self.assertEqual([len(run) for run in plot.runs], [23, 1])
        self.assertEqual(plot.covered_s, 24 * 900)
        for i in range(2, 24):
            self.now += 900
            h.accept(router(self.now, 25 + i))
            self.assertIsNone(router_summary(h, 24, now=self.now).daily)
        self.now += 900
        h.accept(router(self.now, 49))
        s = router_summary(h, 24, now=self.now)
        self.assertEqual((s.daily, s.runway_h, s.evidence_s), (96, 12.75, 21600))
