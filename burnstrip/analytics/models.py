"""Immutable chart data, in epoch seconds and unformatted provider units."""

from dataclasses import dataclass
from typing import Literal

Hours = Literal[1, 6, 24, 168, 720]
Metric = Literal['spend', 'balance', 'burn', 'session', 'weekly']
QuotaMetric = Literal['session', 'weekly']


@dataclass(frozen=True, slots=True)
class Mark:
    start: float
    end: float
    value: float


@dataclass(frozen=True, slots=True)
class Plot:
    metric: Metric
    start: float
    end: float
    runs: tuple[tuple[Mark, ...], ...]
    forecast: tuple[Mark, ...]
    covered_s: float
    last_at: float | None


@dataclass(frozen=True, slots=True)
class RouterSummary:
    """Observed USD, USD/hour rates and a separate trailing-day estimate."""

    spend: float | None
    average: float | None
    peak: float | None
    prior_spend: float | None
    change_pct: float | None
    daily: float | None
    runway_h: float | None
    evidence_s: float | None


@dataclass(frozen=True, slots=True)
class QuotaSummary:
    """Rates are percentage points per hour, not percentages of remaining quota."""

    reset_at: float | None = None
    sustainable: float | None = None
    observed: float | None = None
    evidence_s: float | None = None
    forecast: tuple[Mark, ...] = ()
