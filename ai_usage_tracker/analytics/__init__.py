"""Local analytics. Feed only scheduler-accepted snapshots, never connection tests."""

from collections.abc import Callable, Iterable, Sequence
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from re import fullmatch
from time import time
from typing import Final, Literal, NamedTuple, assert_never

from ..config import ConfigError, Document, Json, read_document, write_document
from ..contracts import Snapshot
from ..paths import state_dir
from ..providers.codex import CodexDisplay, CodexSnapshot
from .claude import ClaudeHistory
from ..providers.openrouter import OpenRouterSnapshot, OpenRouterUsage
from .models import AfterAdjustment, Spend as Spend

DAY: Final = 86400
STEP: Final = 900
LIMIT: Final = 30 * DAY // STEP + 1


class Allowance(NamedTuple):
    at: float
    session: float | None
    weekly: float | None


def buckets(points: Iterable[tuple[float, float | None]], now: float, hours: int) -> list[float | None]:
    """Last reading per rolling interval, oldest first. Never interpolate outages."""
    count = {24: 24, 168: 28, 720: 30}[hours]
    width = hours * 3600 / count
    result: list[float | None] = [None] * count
    for at, value in points:
        if 0 <= now - at < hours * 3600:
            result[-1 - int((now - at) / width)] = value
    return result


def current_credit_period(points: Sequence[Spend]) -> Sequence[Spend]:
    for i in range(len(points) - 1, -1, -1):
        if isinstance(points[i], AfterAdjustment):
            return points[i:]
    return points


def projected_day(points: Sequence[Spend], now: float) -> float | None:
    """Legacy hourly estimate. Use metrics.router_summary for live forecasts."""
    recent = [(p.at, p.total) for p in current_credit_period(points) if 0 <= now - p.at <= DAY]
    if not recent or now - recent[-1][0] > STEP:
        return None
    totals = [total for _, total in recent if total is not None]
    elapsed = recent[-1][0] - recent[0][0]
    if len(totals) != len(recent) or elapsed < 6 * 3600:
        return None
    if any(not 0 < b[0] - a[0] <= 3600 for a, b in pairwise(recent)):
        return None
    if any(b < a for a, b in pairwise(totals)) or sum(b > a for a, b in pairwise(totals)) < 3:
        return None
    return (totals[-1] - totals[0]) * DAY / elapsed


def _number(value: Json, low: float, high: float) -> float:
    if (type(value) is int or type(value) is float) and low <= value <= high:
        return float(value)
    raise ConfigError('Invalid analytics number')


def _rows(raw: Json, now: float) -> Iterable[tuple[int, float, Json, Json]]:
    if not isinstance(raw, list) or len(raw) > LIMIT:
        raise ConfigError('Invalid analytics series')
    last = -1
    for index, row in enumerate(raw):
        if not isinstance(row, list) or len(row) != 3:
            raise ConfigError('Invalid analytics row')
        stamp = _number(row[0], 0, 253402214400)
        if stamp // STEP <= last:
            raise ConfigError('Unordered analytics series')
        last = int(stamp // STEP)
        if 0 <= now - stamp <= 30 * DAY:
            yield index, stamp, row[1], row[2]


class Analytics:
    """Persist new slots and changes to the credit baseline within a slot."""

    def __init__(self, path: Path | None = None, *, demo: bool = False, clock: Callable[[], float] = time):
        self.clock = clock
        self.demo = demo
        self.path = path or state_dir() / 'analytics.json'
        self.claude = ClaudeHistory(None if demo else self.path.with_name('claude-history.json'))
        self.warning = ''
        self.router: list[Spend] = []
        self.codex: list[Allowance] = []
        self.codex_valid = False
        self.usage: OpenRouterUsage | None = None
        self.resets: dict[int, int] = {}
        self.banked_resets: int | None = None
        self.codex_balance: str | None = None
        # Live-only provenance. Slot boundaries survive same-slot replacements.
        self.reset_since: dict[int, float] = {}
        self.breaks: dict[int, set[float]] = {18000: set(), 604800: set()}
        self.router_after: float = -1
        self._keys = ['', '']
        if demo:
            return
        try:
            data = read_document(self.path)
            keys = data.get('keys')
            if not isinstance(keys, list) or len(keys) != 2:
                raise ConfigError('Invalid analytics scopes')
            now = clock()
            raw = data.get('router')
            flags = data.get('router_breaks')
            if 'router_breaks' in data and not (isinstance(raw, list) and isinstance(flags, str)
                                                and len(flags) == len(raw) and not set(flags) - {'0', '1'}):
                raise ConfigError('Invalid analytics breaks')
            router: list[Spend] = []
            for index, at, t, b in _rows(raw, now):
                point = Spend(at, _number(t, 0, 1e65), _number(b, -1e65, 1e65))
                if (isinstance(flags, str) and flags[index] == '1') or (router and point.adjusted_from(router[-1])):
                    point = AfterAdjustment(*point)
                router.append(point)
            codex = [Allowance(at, None if s is None else _number(s, 0, 100),
                               None if w is None else _number(w, 0, 100))
                     for _, at, s, w in _rows(data.get('codex'), now)]
            if any(a.total is None or b.total is None or b.total < a.total for a, b in pairwise(router)):
                raise ConfigError('Invalid analytics counter')
            for i, rows in enumerate((router, codex)):
                key = keys[i]
                if rows:
                    if not isinstance(key, str) or len(key) != 64 or not all(c in '0123456789abcdef' for c in key):
                        raise ConfigError('Invalid analytics scope')
                    self._keys[i] = key
            self.router, self.codex = router, codex
        except FileNotFoundError:
            return
        except (ConfigError, OSError):
            self.warning = 'Saved history unavailable.'

    def invalidate(self, provider: Literal['openrouter', 'codex']) -> None:
        """Call on failed polls, disable or reconfiguration, even with the UI closed."""
        match provider:
            case 'openrouter':
                self.usage = None
                self.router_after = self.router[-1].at if self.router else -1
            case 'codex':
                self.codex_valid = False
                self.resets.clear()
                self.reset_since.clear()
                self.banked_resets = None
                self.codex_balance = None
            case other:
                assert_never(other)

    def accept(self, sample: Snapshot) -> None:
        """Only the offline demo supplies generic snapshots without provider metadata."""
        now = self.clock()
        match sample:
            case OpenRouterSnapshot(usage=u):
                point = Spend(u.fetched_at, float(u.total_usage), float(u.balance))
                if point.total is None or not (0 <= point.total <= 1e65 and abs(point.balance) <= 1e65):
                    self.invalidate('openrouter')
                    return
                scope = sha256(u.key_id.encode()).hexdigest()
                if not self._fresh(self.router, point.at, now):
                    self.invalidate('openrouter')
                    return
                previous = self.router[-1].total if self.router else None
                if scope != self._keys[0] or previous is None or point.total < previous:
                    self.router.clear()
                self._keys[0], self.usage = scope, u
                last_point = self.router[-1] if self.router else None
                marked = (isinstance(last_point, AfterAdjustment) and
                          last_point.at // STEP == point.at // STEP)
                adjusted = last_point is not None and point.adjusted_from(last_point)
                if marked or adjusted:
                    point = AfterAdjustment(*point)
                save = self._append(self.router, point) or adjusted
            case CodexSnapshot(quota=q, resets=resets):
                values = {w.duration: w.remaining for w in q.windows if 0 <= w.remaining <= 100}
                quota = Allowance(q.fetched_at, values.get(18000), values.get(604800))
                if not self._fresh(self.codex, quota.at, now):
                    self.invalidate('codex')
                    return
                scope = sha256(q.scope.encode()).hexdigest()
                if scope != self._keys[1]:
                    self.codex.clear()
                    self.invalidate('codex')
                    for slots in self.breaks.values():
                        slots.clear()
                self._keys[1] = scope
                self.banked_resets = sample.banked_resets
                self.codex_balance = sample.balance
                previous_resets = self.resets.copy()
                self.resets.clear()
                # Codex emits one menu line per window, followed by its optional reset line.
                by_line = dict(resets)
                line = 1
                for window in q.windows:
                    if line in by_line:
                        stamp = by_line[line]
                        if 0 < stamp < 253402214400:
                            self.resets[window.duration] = stamp
                        line += 1
                    line += 1
                for duration, value in ((18000, quota.session), (604800, quota.weekly)):
                    reset = self.resets.get(duration)
                    slots = self.breaks[duration]
                    if self.codex:
                        last = self.codex[-1]
                        before = last.session if duration == 18000 else last.weekly
                        if (value is None or before is None or value > before or
                                reset != previous_resets.get(duration) or
                                quota.at // STEP > last.at // STEP + 1):
                            self.reset_since.pop(duration, None)
                            slots.add(quota.at // STEP)
                            slots.difference_update({s for s in slots if s < now // STEP - LIMIT})
                    if (value is not None and q.scope.strip() and q.scope != 'codex-unidentified'
                            and reset is not None and 0 < reset - quota.at <= duration):
                        self.reset_since.setdefault(duration, quota.at)
                    else:
                        self.reset_since.pop(duration, None)
                save = self._append(self.codex, quota)
                self.codex_valid = True
            case Snapshot(strip=strip) if self.demo:
                if strip.description == 'OpenRouter balance' and fullmatch(r'\$[0-9]{1,12}(?:\.[0-9]{1,8})?', strip.text):
                    self.usage = None
                    self._append(self.router, Spend(now, None, float(strip.text[1:])))
                elif fullmatch(r'[0-9]{1,3}(?:\.[0-9]{1,8})?%', strip.text):
                    value = float(strip.text[:-1])
                    if value > 100:
                        return
                    match strip.description:
                        case 'Codex session allowance remaining':
                            quota = Allowance(now, value, None)
                        case 'Codex weekly allowance remaining':
                            quota = Allowance(now, None, value)
                        case _:
                            return
                    self.invalidate('codex')
                    if isinstance(sample, CodexDisplay):
                        self.codex_balance = sample.balance
                        self.banked_resets = sample.banked_resets
                    self._append(self.codex, quota)
                    self.codex_valid = True
                save = False
            case _:
                return
        for series in (self.router, self.codex):
            while series and series[0].at < now - 30 * DAY:
                series.pop(0)
        if save and not self.demo:
            data: Document = {'keys': [*self._keys], 'router': [list(p) for p in self.router],
                              'codex': [list(p) for p in self.codex]}
            flags = ''.join('1' if isinstance(p, AfterAdjustment) else '0' for p in self.router)
            if '1' in flags:
                data['router_breaks'] = flags
            try:
                write_document(self.path, data, replace=True)
                self.warning = ''
            except (ConfigError, OSError):
                self.warning = 'Local history could not be saved.'

    @staticmethod
    def _fresh(rows: Sequence[Spend | Allowance], at: float, now: float) -> bool:
        return 0 <= at <= now <= at + 30 * DAY and (not rows or at > rows[-1].at)

    @staticmethod
    def _append[T: (Spend, Allowance)](rows: list[T], point: T) -> bool:
        if rows and rows[-1].at // STEP == point.at // STEP:
            rows[-1] = point
            return False
        rows.append(point)
        return True
