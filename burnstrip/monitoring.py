"""Pure analysis of accepted readings. Times are Unix seconds, amounts are USD."""

from dataclasses import dataclass
from decimal import Decimal
from math import isfinite

from .config import Codex, OpenRouter


@dataclass(frozen=True, slots=True, repr=False)
class Spending:
    fetched_at: float
    total_usage: Decimal
    balance: Decimal
    scope: str = ''  # Change this opaque tag when switching counters.


@dataclass(frozen=True, slots=True, repr=False)
class History:
    samples: tuple[Spending, ...] = ()


@dataclass(frozen=True, slots=True)
class Burn:
    balance_drop: Decimal
    spent: Decimal
    elapsed: float
    per_minute: Decimal
    rolling_per_minute: Decimal


def analyze(history: History, current: Spending, settings: OpenRouter) -> tuple[History, Burn | None]:
    """Keep whole intervals ending inside the window, including idle time."""
    if not (isfinite(current.fetched_at) and current.total_usage.is_finite()
            and current.balance.is_finite() and current.total_usage >= 0):
        return History(), None
    samples = history.samples
    if not samples or samples[-1].scope != current.scope:
        return History((current,)), None
    previous = samples[-1]
    elapsed = current.fetched_at - previous.fetched_at
    spent = current.total_usage - previous.total_usage
    if spent < 0 or not 0 < elapsed <= settings['baseline_gap_seconds']:
        return History((current,)), None

    cutoff = current.fetched_at - settings['rolling_window_seconds']
    first = 0
    while first + 1 < len(samples) and samples[first + 1].fetched_at <= cutoff:
        first += 1
    # Cumulative deltas telescope; top-ups affect only balance_drop.
    start = samples[first]
    rolling = (current.total_usage - start.total_usage) * 60 / Decimal(str(current.fetched_at - start.fetched_at))
    burn = Burn(previous.balance - current.balance, spent, elapsed, spent * 60 / Decimal(str(elapsed)), rolling)
    return History((*samples[first:], current)), burn


@dataclass(frozen=True, slots=True)
class Window:
    duration: int  # seconds
    remaining: float  # percent

    def level(self, settings: Codex) -> int:
        """Higher levels bypass an existing cooldown."""
        if self.remaining <= 0:
            return 3
        if self.remaining <= settings['critical_percent']:
            return 2
        return int(self.remaining <= settings['warning_percent'])


@dataclass(frozen=True, slots=True, repr=False)
class Quota:
    """Use an opaque scope per account; absent status flags mean unknown."""

    fetched_at: float
    scope: str
    windows: tuple[Window, ...] = ()
    allowed: bool | None = None
    limit_reached: bool | None = None
