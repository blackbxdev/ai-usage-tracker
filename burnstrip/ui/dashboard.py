from collections.abc import Callable
from decimal import Decimal
from typing import Final

import gi

gi.require_version('Gtk', '3.0')
from gi.repository import Gdk, GLib, Gtk, Pango

from ..analytics import STEP
from ..analytics.models import Plot, QuotaSummary, RouterSummary
from .chart import Chart

TITLES: Final = {'spend': 'Account spending', 'balance': 'Credit balance',
                 'burn': 'Burn rate (USD/h)', 'session': 'Session remaining',
                 'weekly': 'Weekly remaining'}


def duration(seconds: float) -> str:
    if seconds < 60:
        return '<1m'
    hours, minutes = divmod(int(seconds / 60), 60)
    if hours >= 24:
        days, hours = divmod(hours, 24)
        return f'{days}d' + (f' {hours}h' if hours else '')
    return ' '.join(part for part in (f'{hours}h' if hours else '', f'{minutes}m' if minutes else '') if part)


def freshness(age: float, cached: bool = False) -> str:
    if age < 0:
        return 'Stale · check clock'
    when = 'just now' if age < 60 else duration(age) + ' ago'
    return ('Stale · ' if cached or age > STEP else 'Updated ') + when


def money(value: Decimal | float | None) -> str:
    if value is None:
        return '—'
    if 0 < abs(value) < .01:
        return f'${value:.3g}'
    return f'${value:,.2f}'


def hourly(value: float | None) -> str:
    return '—' if value is None else money(value) + '/h'


def comparison(summary: RouterSummary) -> str:
    if summary.prior_spend is None:
        return 'Prior period unavailable'
    change = f' ({summary.change_pct:+.1f}%)' if summary.change_pct is not None else ''
    return f'Prior spend {money(summary.prior_spend)}{change}'


def outlook(summary: RouterSummary) -> str:
    if summary.daily is None or summary.evidence_s is None:
        return 'Runway unavailable · needs recent continuous spending'
    runway = duration(summary.runway_h * 3600) if summary.runway_h is not None else '—'
    return (f'Est. runway {runway}   ·   Next 24h ≈ {money(summary.daily)}'
            f' at the last {duration(summary.evidence_s)} pace')


def pace(summary: QuotaSummary, stamp: Callable[[float], str]) -> str:
    if summary.observed is None or summary.evidence_s is None or not summary.forecast:
        return 'Observed only · no reliable forecast yet'
    end = summary.forecast[-1]
    return (f'Used {summary.observed:.3g} points/h over {duration(summary.evidence_s)}'
            f'   ·   Dashed forecast: {end.value:.3g}% at {stamp(end.end)}')


def label(box: Gtk.Box, text: str = '') -> Gtk.Label:
    widget = Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
    box.add(widget)
    return widget


def show(widget: Gtk.Widget, visible: bool) -> None:
    # The runtime calls show_all again when presenting an existing window.
    widget.set_no_show_all(not visible)
    widget.set_visible(visible)


class Figures(Gtk.Box):
    def __init__(self, page: Gtk.Box, names: tuple[str, ...]):
        super().__init__(homogeneous=True, spacing=12)
        page.add(self)
        self.names = names
        self.values = [label(self) for _ in names]

        self._numbers: tuple[str, ...] = ()
        self.connect('size-allocate', self._fit)

    def display(self, *values: str, first: str | None = None) -> None:
        self._numbers = tuple(GLib.markup_escape_text(value) for value in values)
        self._titles = (first or self.names[0], *self.names[1:])
        for widget, name, value in zip(self.values, self._titles, values, strict=True):
            widget.get_accessible().set_name(f'{name}: {value if value != "—" else "unavailable"}')
        self._fit(self, self.get_allocation())

    def _fit(self, _, rect: Gdk.Rectangle) -> None:
        if not self._numbers:
            return
        columns = len(self.values)
        available = (rect.width - self.get_spacing() * (columns - 1)) // columns
        layout = self.create_pango_layout('')
        for size in ('xx-large', 'x-large', 'large', 'medium'):
            numbers = [f'<span size="{size}" weight="bold">{v}</span>' for v in self._numbers]
            layout.set_markup('\n'.join(numbers), -1)
            if rect.width <= 1 or layout.get_pixel_size()[0] <= available:
                self.set_orientation(Gtk.Orientation.HORIZONTAL)
                break
        else:
            self.set_orientation(Gtk.Orientation.VERTICAL)
        for widget, title, number in zip(self.values, self._titles, numbers, strict=True):
            markup = f'{title}\n{number}'
            if widget.get_label() != markup:
                widget.set_markup(markup)


class Trend(Gtk.Box):
    def __init__(self, page: Gtk.Box):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        page.pack_start(self, True, True, 0)
        heading = Gtk.Box(spacing=8)
        self.add(heading)
        self.title = label(heading)
        self.coverage = label(heading)
        self.coverage.set_hexpand(True)
        self.coverage.set_xalign(1)
        self.chart = Chart()
        self.pack_start(self.chart, True, True, 0)
        self.note = label(self)

    def display(self, plot: Plot, stamp: Callable[[float], str]) -> None:
        quota = plot.metric in ('session', 'weekly')
        self.title.set_markup(f'<big><b>{TITLES[plot.metric]}</b></big>')
        percent = 100 * plot.covered_s / (plot.end - plot.start)
        coverage = '<1' if 0 < percent < 1 else str(int(percent))
        self.coverage.set_text(f'{coverage}% coverage')
        self.coverage.set_tooltip_text(f'{stamp(plot.start)} – {stamp(plot.end)}')
        message = ('Breaks mark resets or missing readings.' if quota else
                   'Gaps and credit adjustments are excluded from spend.')
        if not plot.runs:
            message = ('No quota readings in this range.' if quota else
                       'No comparable intervals. Try Balance or a longer range.')
        self.note.set_text(message)
        show(self.note, not plot.runs or percent < 100 or len(plot.runs) > 1)

        def value(number: float) -> str:
            if quota:
                return f'{number:.4g}%'
            return hourly(number) if plot.metric == 'burn' else money(number)

        self.chart.set_plot(plot, stamp, value)
