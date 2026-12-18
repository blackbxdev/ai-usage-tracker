from itertools import pairwise
from math import fsum
from typing import Final, assert_never

from . import DAY, STEP, Analytics, current_credit_period
from .models import AfterAdjustment, Hours, Mark, Metric, Plot, QuotaMetric, QuotaSummary, RouterSummary, Spend

_DURATION: Final = {'session': 18000, 'weekly': 604800}


def _adjacent(a: float, b: float) -> bool:
    return b // STEP == a // STEP + 1 and 0 < b - a <= 2 * STEP


def _spend(a: Spend, b: Spend) -> float | None:
    if not _adjacent(a.at, b.at) or a.total is None or b.total is None or b.total < a.total:
        return None
    if isinstance(b, AfterAdjustment) or b.adjusted_from(a):
        return None
    return b.total - a.total


def _quota_runs(history: Analytics, metric: QuotaMetric, start: float) -> list[list[Mark]]:
    runs: list[list[Mark]] = []
    breaks = history.breaks[_DURATION[metric]]
    last = None
    for row in history.codex:
        if row.at < start:
            continue
        value = row.session if metric == 'session' else row.weekly
        if value is None:
            last = None
            continue
        if (last is None or not _adjacent(last.end, row.at) or value > last.value
                or row.at // STEP in breaks):
            runs.append([])
        last = Mark(row.at, row.at, value)
        runs[-1].append(last)
    return runs


def quota_summary(history: Analytics, metric: QuotaMetric, *, now: float) -> QuotaSummary:
    duration = _DURATION[metric]
    reset = history.resets.get(duration)
    if not history.codex or reset is None or not 0 < reset - now <= duration:
        return QuotaSummary()
    row = history.codex[-1]
    left = row.session if metric == 'session' else row.weekly
    if left is None or not 0 <= now - row.at <= STEP or reset - row.at > duration:
        return QuotaSummary()
    sustainable = left * 3600 / (reset - now)
    pace = QuotaSummary(reset, sustainable)
    since = history.reset_since.get(duration)
    if since is None:
        return pace
    runs = _quota_runs(history, metric, since)
    if len(runs) != 1 or len(runs[0]) < 5:
        return pace
    run = runs[0]
    span = row.at - run[0].start
    drop = run[0].value - left
    if span < (3600 if metric == 'session' else DAY) or drop < 3:
        return pace
    if sum(a.value > b.value for a, b in pairwise(run)) < 3:
        return pace
    rate = drop / span
    horizon = min(left / rate, reset - row.at, span)
    end = row.at + horizon
    if end <= now:
        return pace
    forecast = (run[-1], Mark(end, end, max(0, left - rate * horizon)))
    return QuotaSummary(reset, sustainable, rate * 3600, span, forecast)


def build_plot(history: Analytics, metric: Metric, hours: Hours, *, now: float) -> Plot:
    start = now - hours * 3600
    runs: list[list[Mark]] = []
    forecast: tuple[Mark, ...] = ()
    last_at = None
    covered = 0.0
    match metric:
        case 'session' | 'weekly':
            for run in _quota_runs(history, metric, start):
                visible = [m for m in run if m.end <= now]
                if visible:
                    runs.append(visible)
                    last_at = visible[-1].end
                    covered += last_at - visible[0].start
            forecast = quota_summary(history, metric, now=now).forecast
        case 'balance' | 'burn' | 'spend':
            previous = None
            for point in history.router:
                if not start <= point.at <= now:
                    previous = None
                    continue
                if point.total is not None or metric == 'balance':
                    last_at = point.at
                amount = _spend(previous, point) if previous is not None else None
                if amount is not None and previous is not None:
                    dt = point.at - previous.at
                    covered += dt
                    if metric != 'balance':
                        if not runs or runs[-1][-1].end != previous.at:
                            runs.append([])
                        value = amount if metric == 'spend' else amount * 3600 / dt
                        runs[-1].append(Mark(previous.at, point.at, value))
                if metric == 'balance':
                    if amount is None:
                        runs.append([])
                    runs[-1].append(Mark(point.at, point.at, point.balance))
                previous = point
        case other:
            assert_never(other)
    return Plot(metric, start, now, tuple(map(tuple, runs)), forecast, covered, last_at)


def _projection(history: Analytics, now: float) -> tuple[float, float] | None:
    usage = history.usage
    rows = [p for p in current_credit_period(history.router)
            if p.at >= now - DAY and p.at > history.router_after]
    if len(rows) < 24 or usage is None or usage.fetched_at != rows[-1].at:
        return None
    span = rows[-1].at - rows[0].at
    if not 0 <= now - rows[-1].at <= STEP or span < 6 * 3600:
        return None
    amounts = []
    for a, b in pairwise(rows):
        amount = _spend(a, b)
        if amount is None:
            return None
        amounts.append(amount)
    if sum(n > 0 for n in amounts) < 3:
        return None
    return fsum(amounts) * DAY / span, span


def router_summary(history: Analytics, hours: Hours, *, now: float) -> RouterSummary:
    plot = build_plot(history, 'spend', hours, now=now)
    marks = [m for run in plot.runs for m in run]
    spend = fsum(m.value for m in marks) if marks else None
    average = spend * 3600 / plot.covered_s if spend is not None else None
    peak = max((m.value * 3600 / (m.end - m.start) for m in marks), default=None)
    prior = change = None
    threshold = hours * 3600 * 0.9
    if hours != 720 and spend is not None and plot.covered_s >= threshold:
        before = build_plot(history, 'spend', hours, now=plot.start)
        if before.covered_s >= threshold:
            prior = fsum(m.value for run in before.runs for m in run)
            if prior > 0:
                change = (spend - prior) * 100 / prior
    daily = span = runway = None
    projection = _projection(history, now)
    if projection is not None:
        daily, span = projection
        balance = history.router[-1].balance
        if balance > 0:
            runway = balance * 24 / daily
    return RouterSummary(spend, average, peak, prior, change, daily, runway, span)
