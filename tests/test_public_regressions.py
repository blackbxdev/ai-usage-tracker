import os
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from ai_usage_tracker.config import default_config
from ai_usage_tracker.contracts import MenuLine, StripValue
from ai_usage_tracker.monitoring import Quota
from ai_usage_tracker.paths import state_dir
from ai_usage_tracker.providers.codex import CodexSnapshot
from ai_usage_tracker.providers.openrouter import OpenRouterUsage
from ai_usage_tracker.readings import LocalTime, Readings, Totals


def reading(instant: str, total: int, key: int | None) -> OpenRouterUsage:
    return OpenRouterUsage(
        fetched_at=datetime.fromisoformat(instant).timestamp(),
        balance=Decimal(100 - total), total_usage=Decimal(total),
        key_id='sample-a', key_usage=None if key is None else Decimal(key),
        key_remaining=None, key_limit=None, key_daily=None, key_weekly=None, key_monthly=None,
    )


class PublicRegressions(TestCase):
    def setUp(self) -> None:
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=root, XDG_STATE_HOME=root + '/state',
                                     XDG_CACHE_HOME=root + '/cache', XDG_CONFIG_HOME=root + '/config'))
        self.settings = default_config()
        self.settings['general'].update(timezone='America/New_York', time_format='24h')
        self.local = LocalTime(self.settings)

    def test_short_sunday_ends_at_local_midnight_without_resetting_month(self) -> None:
        Totals().observe(reading('2026-03-08T05:00Z', 40, 10), self.local, 2)
        before = Totals().observe(reading('2026-03-09T03:59Z', 42, 12), self.local, 2)
        self.assertIn('today $2.00 · week $2.00* · month $2.00*', before[1].text)

        after = Totals().observe(reading('2026-03-09T04:00Z', 43, 13), self.local, 2)
        self.assertIn('today $0.00 · week $0.00 · month $3.00*', after[1].text)

    def test_midweek_month_boundary_keeps_monday_baseline(self) -> None:
        Totals().observe(reading('2026-03-30T04:00Z', 40, 10), self.local, 2)
        lines = Totals().observe(reading('2026-04-01T04:00Z', 47, 14), self.local, 2)
        self.assertIn('today $0.00 · week $4.00 · month $0.00', lines[1].text)
        self.assertNotIn('*', lines[1].text)

    def test_changed_scope_starts_partial_periods_even_when_counters_increase(self) -> None:
        Totals().observe(reading('2026-04-08T15:00Z', 20, 5), self.local, 2)
        changed = replace(reading('2026-04-08T16:00Z', 60, 30), key_id='sample-b')
        lines = Totals().observe(changed, self.local, 2)
        self.assertIn(': $0.00 ', lines[0].text)
        self.assertIn('today $0.00* · week $0.00* · month $0.00*', lines[1].text)
        self.assertIn('Partial period', lines[2].text)

    def test_missing_key_counter_never_creates_or_replaces_a_baseline(self) -> None:
        path = state_dir() / 'key-periods.json'
        lines = Totals().observe(reading('2026-04-08T15:00Z', 20, None), self.local, 2)
        self.assertIn('unavailable', lines[1].text)
        self.assertFalse(path.exists())
        Totals().observe(reading('2026-04-08T16:00Z', 21, 5), self.local, 2)
        saved = path.read_bytes()
        Totals().observe(reading('2026-04-08T17:00Z', 22, None), self.local, 2)
        self.assertEqual(path.read_bytes(), saved)
        resumed = Totals().observe(reading('2026-04-08T18:00Z', 24, 7), self.local, 2)
        self.assertIn(': $4.00 ', resumed[0].text)
        self.assertIn('today $2.00*', resumed[1].text)

    def test_decrease_above_initial_baseline_resets_only_the_affected_counter(self) -> None:
        Totals().observe(reading('2026-04-08T15:00Z', 20, 5), self.local, 2)
        Totals().observe(reading('2026-04-08T16:00Z', 30, 10), self.local, 2)
        key_reset = Totals().observe(reading('2026-04-08T17:00Z', 31, 7), self.local, 2)
        self.assertIn(': $11.00 ', key_reset[0].text)
        self.assertIn('today $0.00* · week $0.00* · month $0.00*', key_reset[1].text)

        account_reset = Totals().observe(reading('2026-04-08T18:00Z', 25, 8), self.local, 2)
        self.assertIn(': $0.00 ', account_reset[0].text)
        self.assertIn('today $1.00* · week $1.00* · month $1.00*', account_reset[1].text)

    def test_top_up_after_restart_preserves_fractional_daily_spend(self) -> None:
        start = reading('2026-01-08T05:00Z', 20, 5)
        Totals().observe(start, self.local, 2)
        later = replace(start, fetched_at=start.fetched_at + 60, balance=Decimal(120),
                        total_usage=Decimal('22.375'))
        lines = Totals().observe(later, self.local, 3)
        self.assertIn(': $2.375 ', lines[0].text)

    def test_absolute_time_uses_local_date_and_minute_precision(self) -> None:
        stamp = datetime.fromisoformat('2025-12-12T20:21:59Z').timestamp()
        self.assertEqual(self.local.display(stamp), 'Dec 12 Fri 15:21')
        self.settings['general']['time_format'] = '12h'
        local = LocalTime(self.settings)
        self.assertEqual(local.display(stamp), 'Dec 12 Fri 3:21 PM')
        next_day = datetime.fromisoformat('2025-12-06T02:04Z').timestamp()
        self.assertEqual(local.display(next_day), 'Dec 5 Fri 9:04 PM')

    def test_system_clock_follows_locale_without_seconds(self) -> None:
        from unittest.mock import patch

        self.settings['general']['time_format'] = 'system'
        stamp = datetime.fromisoformat('2025-12-12T20:21:59Z').timestamp()
        for pattern, expected in [('%r', '3:21 PM'), ('%I:%M:%S %p', '3:21 PM'), ('%H:%M:%S', '15:21')]:
            with self.subTest(pattern=pattern), patch('locale.nl_langinfo', return_value=pattern):
                self.assertEqual(LocalTime(self.settings).display(stamp), 'Dec 12 Fri ' + expected)

    def test_twelve_hour_update_and_reset_distinguish_midnight_from_noon(self) -> None:
        self.settings['general']['time_format'] = '12h'
        midnight = datetime.fromisoformat('2026-01-08T05:00Z').timestamp()
        sample = CodexSnapshot(StripValue('60%', 'Weekly'), (MenuLine('Reset'),),
                               quota=Quota(midnight, 'sample'), resets=((0, int(midnight) + 43200),))
        view = Readings(self.fail).accept(sample, self.settings)
        self.assertEqual(view.menu[0].text, 'Resets: Jan 8 Thu 12:00 PM')
        self.assertEqual(view.menu[1].text, 'Updated: Jan 8 Thu 12:00 AM (America/New_York)')

    @skipUnless(os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') == '1', 'Requires isolated Xvfb')
    def test_previous_cache_cleanup_preserves_restarted_renderer_image(self) -> None:
        from ai_usage_tracker.ui.strip import IconCache, StripRenderer

        old, current = IconCache(), IconCache()
        self.addCleanup(current.close)
        values = {'codex': StripValue('60%', 'Weekly')}
        style = self.settings['appearance']
        previous = old.save(StripRenderer().render(values, style))
        latest = current.save(StripRenderer().render(values, style))
        old.close()
        self.assertFalse(previous.exists())
        self.assertTrue(latest.is_file())
