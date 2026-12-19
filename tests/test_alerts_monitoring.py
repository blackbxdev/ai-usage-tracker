from decimal import Decimal
from unittest import TestCase

from ai_usage_tracker.config import default_config
from ai_usage_tracker.monitoring import Burn, History, Spending, analyze


def sample(at: float, used: int, balance: int = 0) -> Spending:
    return Spending(at, Decimal(used), Decimal(balance))


class SpendingTests(TestCase):
    def setUp(self) -> None:
        self.settings = default_config()['providers']['openrouter']
        self.settings['rolling_window_seconds'] = 60
        self.start = History((sample(0, 10, 3),))

    def test_top_up_does_not_hide_actual_rate(self) -> None:
        _, burn = analyze(self.start, sample(40, 11, 52), self.settings)
        self.assertEqual(burn, Burn(Decimal(-49), Decimal(1), 40, Decimal('1.5'), Decimal('1.5')))

    def test_weighted_idle_time_and_cutoff(self) -> None:
        history, _ = analyze(self.start, sample(10, 11), self.settings)
        history, burn = analyze(history, sample(60, 11), self.settings)
        assert burn is not None
        self.assertEqual((burn.per_minute, burn.rolling_per_minute), (0, 1))
        _, burn = analyze(history, sample(70, 11), self.settings)
        assert burn is not None
        self.assertEqual(burn.rolling_per_minute, 0)

    def test_discontinuities_replace_entire_baseline(self) -> None:
        history, _ = analyze(self.start, sample(10, 11), self.settings)
        for reading in (sample(10, 12), sample(9, 12), sample(101, 12), sample(20, 1),
                        Spending(20, Decimal(12), Decimal(0), scope='other')):
            with self.subTest(at=reading.fetched_at):
                self.assertEqual(analyze(history, reading, self.settings), (History((reading,)), None))
