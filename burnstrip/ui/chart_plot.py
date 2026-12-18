"""Time geometry shared by the raster and the chart cursor."""

from collections.abc import Iterator
from itertools import chain, pairwise
from math import ceil, floor, hypot, log10
from typing import NamedTuple, Protocol

from PIL import Image, ImageDraw


class Reading(Protocol):
    @property
    def start(self) -> float: ...
    @property
    def end(self) -> float: ...
    @property
    def value(self) -> float: ...


type Run = tuple[Reading, ...]


class Plot(Protocol):
    @property
    def metric(self) -> str: ...
    @property
    def start(self) -> float: ...
    @property
    def end(self) -> float: ...
    @property
    def runs(self) -> tuple[Run, ...]: ...
    @property
    def forecast(self) -> Run: ...


class _Bar(NamedTuple):
    start: float
    end: float
    value: float


def _bars(run: Run, seconds: float) -> Iterator[Reading]:
    """Stop accumulating at four pixels or a discontinuity, whichever comes first."""
    bar = run[0]
    for mark in run[1:]:
        if bar.end != mark.start or bar.end - bar.start >= seconds:
            yield bar
            bar = mark
        else:
            bar = _Bar(bar.start, mark.end, bar.value + mark.value)
    yield bar


class Series:
    def __init__(self, plot: Plot, width: int):
        self.plot = plot
        self.width = width
        self.end = max(plot.end, plot.forecast[-1].end) if plot.forecast else plot.end
        self.seconds = (self.end - plot.start) / (width - 1)
        self.bars = plot.metric == 'spend'
        self.quota = plot.metric in ('session', 'weekly')
        self.runs = tuple(tuple(_bars(run, 4 * self.seconds)) if self.bars else run
                          for run in plot.runs if run)
        observed = tuple(chain.from_iterable(self.runs))
        self.count = len(observed)
        self.marks = observed + plot.forecast
        self._painted: dict[int, list[int]] = {}
        if self.bars:
            for i, mark in enumerate(observed):
                for x in self._bar_pixels(mark):
                    self._painted.setdefault(x, []).append(i)
        values = [m.value for m in self.marks]
        self.low, self.high = 0., 100.
        if not self.quota:
            peak = max(values, default=0.)
            if plot.metric == 'balance':
                base = min(values, default=0.)
                pad = max(.02, (peak - base) * .1, abs(peak) * 1e-12)
                self.low, self.high = base - pad, peak + pad
            else:
                step = 10 ** floor(log10(max(.04, peak) / 4))
                self.high = 4 * step * ceil(max(.04, peak) / (4 * step))

    def x(self, at: float) -> float:
        return (at - self.plot.start) / self.seconds

    def _bar_pixels(self, mark: Reading) -> range:
        left, right = round(self.x(mark.start)), round(self.x(mark.end))
        inset = min(4, (right - left) // 10)
        return range(left + inset, max(left + inset + 1, right - inset - 1))

    def hit(self, x: float, y: int | None = None) -> int | None:
        """Snap only within a run; allow a small target for isolated points."""
        if self.bars:
            for i in reversed(self._painted.get(floor(x), [])):
                if y is None or self._y(self.marks[i]) <= y <= self.bottom:
                    return i
            return next((i for i, mark in enumerate(self.marks)
                         if self.x(mark.start) <= x < self.x(mark.end)), None)
        offset = 0
        closest = None
        best = float('inf')
        for run in (*self.runs, self.plot.forecast):
            if run and self.x(run[0].start) - 3 <= x <= self.x(run[-1].end) + 3:
                inside = self.x(run[0].start) <= x <= self.x(run[-1].end)
                if inside:
                    best = float('inf')
                for i, mark in enumerate(run):
                    distance = max(0., self.x(mark.start) - x, x - self.x(mark.end))
                    if distance < best:
                        closest, best = offset + i, distance
                if inside:
                    return closest
            offset += len(run)
        return closest

    def render(self, height: int, dark: bool) -> Image.Image:
        """Transparent background so GTK can supply the surrounding surface."""
        image = Image.new('RGBA', (self.width, height))
        draw = ImageDraw.Draw(image)
        self.ink = (255, 255, 255) if dark else (20, 26, 34)
        self.accent = '#ffba48' if dark else '#b66800'
        if self.quota:
            self.accent = '#78bdff' if dark else '#166cc1'
        self.top = height // 10
        self.bottom = height - self.top - 1
        for i in range(5):
            y = round(self.top + i * (self.bottom - self.top) / 4)
            draw.line((0, y, self.width, y), (*self.ink, 55 if i == 4 else 30))
        for i in range(1, 4):
            x = round((self.width - 1) * i / 4)
            draw.line((x, self.top, x, self.bottom), (*self.ink, 18))
        for run in self.runs:
            self._observed(draw, run)
        if self.plot.forecast:
            now = self.x(self.plot.end)
            draw.line((now, self.top, now, self.bottom), (*self.ink, 110))
            for a, b in pairwise(self.plot.forecast):
                x, y = self.x(a.end), self._y(a)
                dx, dy = self.x(b.end) - x, self._y(b) - y
                length = hypot(dx, dy)
                for t in range(0, ceil(length), 10):
                    points = [(x + dx*s/length, y + dy*s/length)
                              for s in (t, min(t+5, length))]
                    draw.line(points, self.accent, 3)
        return image

    def _y(self, mark: Reading) -> int:
        fraction = (mark.value - self.low) / (self.high - self.low)
        return round(self.bottom - fraction * (self.bottom - self.top))

    def _observed(self, draw: ImageDraw.ImageDraw, run: Run) -> None:
        points = []
        for mark in run:
            y = self._y(mark)
            if self.bars:
                pixels = self._bar_pixels(mark)
                draw.rectangle((pixels[0], y, pixels[-1], self.bottom), self.accent)
            else:
                left, right = round(self.x(mark.start)), round(self.x(mark.end))
                points.append((left, y))
                if mark.start != mark.end:
                    points.append((right, y))
        if points:
            draw.line(points, self.accent, 3)
            for x, y in points if len(points) <= 12 else points[-1:]:
                draw.ellipse((x-2, y-2, x+2, y+2), self.accent)

    def cursor(self, image: Image.Image, index: int) -> Image.Image:
        mark = self.marks[index]
        x, y = round(self.x((mark.start + mark.end) / 2)), self._y(mark)
        result = image.copy()
        draw = ImageDraw.Draw(result)
        draw.line((x, self.top, x, self.bottom), self.ink)
        draw.line((0, y, x, y), self.ink)
        draw.ellipse((x-5, y-5, x+5, y+5), self.accent, self.ink, 2)
        return result
