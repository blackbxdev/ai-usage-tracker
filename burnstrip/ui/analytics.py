"""Native read-only view of accepted samples. No provider or browser transport."""

from collections.abc import Callable
from decimal import Decimal

import gi

gi.require_version('Gtk', '3.0')
from gi.repository import Gtk

from ..analytics import Analytics, buckets, projected_day
from ..config import Config
from ..providers.openrouter import ACTIVITY, DASHBOARD
from ..readings import LocalTime


def _line(box: Gtk.Box, text: str, heading: bool = False) -> None:
    label = Gtk.Label(label=text, xalign=0, wrap=True)
    if heading:
        label.get_style_context().add_class('title')
    box.pack_start(label, False, False, 0)


def _bar(box: Gtk.Box, name: str, percent: float | None) -> None:
    if percent is None:
        _line(box, name + ' · unavailable')
        return
    text = f'{name} · {percent:g}% remaining'
    bar = Gtk.ProgressBar(fraction=percent / 100, show_text=True, text=text)
    bar.get_accessible().set_name(text)
    box.add(bar)


def _money(value: Decimal | float | None) -> str:
    return 'unavailable' if value is None else f'${value:,.2f}'


class AnalyticsWindow(Gtk.Window):
    def __init__(self, history: Analytics, config: Config, open_url: Callable[[str], None]):
        super().__init__(title='Burnstrip Analytics')
        self.set_default_size(640, 560)
        self.history = history
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, border_width=12)
        self.add(root)
        header = Gtk.Box(spacing=12)
        self.status = Gtk.Label(xalign=0, wrap=True)
        header.pack_start(self.status, True, True, 0)
        self.period = Gtk.ComboBoxText()
        self.period.get_accessible().set_name('Chart range')
        for name in ('24h', '7d', '30d'):
            self.period.append_text(name)
        self.period.set_active(0)
        header.add(self.period)
        root.add(header)
        self.tabs = Gtk.Notebook()
        root.pack_start(self.tabs, True, True, 0)
        self.pages: list[Gtk.Box] = []
        for name in ('Overview', 'OpenRouter', 'Codex'):
            scroll = Gtk.ScrolledWindow()
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, border_width=16)
            scroll.add(page)
            self.tabs.append_page(scroll, Gtk.Label(label=name))
            self.pages.append(page)
        self.links: list[Gtk.Button] = []
        actions = Gtk.Box(spacing=12)
        for action in (DASHBOARD, ACTIVITY):
            button = Gtk.Button(label=action.label)
            if not history.demo:
                button.connect('clicked', lambda _, url=action.url: open_url(url))
            self.links.append(button)
            actions.add(button)
        root.add(actions)
        self.period.connect('changed', lambda _: self.refresh(self.config))
        self.refresh(config)

    def refresh(self, config: Config) -> None:
        """Redraw on the GTK thread after acceptance or a settings change."""
        self.config = config
        self.local = LocalTime(config)
        self.now = self.history.clock()
        self.hours = (24, 168, 720)[self.period.get_active()]
        source = 'Demo · memory only' if self.history.demo else 'Local history'
        self.status.set_text(f'{source} · {self.local.name}  {self.history.warning}')
        for button in self.links:
            button.set_sensitive(not self.history.demo and config['providers']['openrouter']['enabled'])
        overview, router, codex = self.pages
        for page in self.pages:
            for child in page.get_children():
                child.destroy()
        self._router(overview)
        overview.add(Gtk.Separator())
        self._codex(overview)
        self._router(router)
        self._codex(codex)
        self.tabs.show_all()

    def _stamp(self, at: float) -> str:
        return self.local.at(at).strftime('%b %d ') + self.local.display(at)

    def _router(self, page: Gtk.Box) -> None:
        rows = self.history.router
        if not self.config['providers']['openrouter']['enabled']:
            _line(page, 'OpenRouter is disabled.')
            return
        if not rows:
            _line(page, 'OpenRouter · waiting for the first balance reading.')
            return
        last = rows[-1]
        _line(page, f'OpenRouter balance   {_money(last.balance)}', True)
        _line(page, 'Last provider reading · ' + self._stamp(last.at))
        recent = [p for p in rows if 0 <= self.now - p.at < self.hours * 3600]
        if last.total is None:
            _line(page, 'Local spend · unavailable in sample data')
        elif len(recent) >= 2 and recent[0].total is not None:
            spent = last.total - recent[0].total
            _line(page, f'Local spend (partial) · {_money(spent)} since {self._stamp(recent[0].at)}')
        else:
            _line(page, 'Local spend · need two readings in this range.')
        daily = projected_day(rows, self.now)
        if daily is not None and self.history.usage is not None:
            _line(page, f'Projected next 24h · {_money(daily)} at the recent average rate')
        if page is self.pages[0]:
            return
        self._chart(page, [(p.at, p.balance) for p in rows], 'Balance')
        page.add(Gtk.Separator())
        _line(page, 'Provider key usage', True)
        usage = self.history.usage
        if usage is None:
            _line(page, 'Unavailable in sample data.' if self.history.demo else 'Waiting for a new key reading.')
            return
        _line(page, f'Day {_money(usage.key_daily)}   ·   Week {_money(usage.key_weekly)}   ·   Month {_money(usage.key_monthly)}')
        _line(page, f'Total {_money(usage.key_usage)}   ·   Limit {_money(usage.key_limit)}   ·   Remaining {_money(usage.key_remaining)}')
        if usage.key_limit and usage.key_remaining is not None and 0 <= usage.key_remaining <= usage.key_limit:
            _bar(page, 'Key allowance', float(100 * usage.key_remaining / usage.key_limit))

    def _codex(self, page: Gtk.Box) -> None:
        rows = self.history.codex
        if not self.config['providers']['codex']['enabled']:
            _line(page, 'Codex is disabled.')
            return
        if not rows:
            _line(page, 'Codex · waiting for the first allowance reading.')
            return
        last = rows[-1]
        _line(page, 'Codex allowance', True)
        _line(page, 'Last provider reading · ' + self._stamp(last.at))
        _bar(page, 'Session (5h)', last.session)
        _bar(page, 'Weekly (7d)', last.weekly)
        banked = self.history.banked_resets
        _line(page, f'Banked reset credits: {banked if banked is not None else "unavailable"}')
        if page is self.pages[0]:
            return
        for duration, name in ((18000, 'Session'), (604800, 'Weekly')):
            reset = self.history.resets.get(duration)
            if reset is not None:
                _line(page, f'{name} resets · {self._stamp(reset)}')
        self._chart(page, [(p.at, p.session) for p in rows], 'Session remaining')
        self._chart(page, [(p.at, p.weekly) for p in rows], 'Weekly remaining')

    def _chart(self, page: Gtk.Box, points: list[tuple[float, float | None]], name: str) -> None:
        values = buckets(points, self.now, self.hours)
        known = [v for v in values if v is not None]
        if not known:
            _line(page, f'{name} · no readings in this range')
            return
        money = name == 'Balance'
        low, high = (min(0, min(known)), max(0, max(known))) if money else (0, 100)
        width = self.hours // len(values)
        coverage = 'Partial' if len(known) < len(values) else 'Local'
        _line(page, f'{name} · {coverage} · last reading per {width}h · gaps marked —', True)
        plot = Gtk.Box(homogeneous=True, spacing=5)
        for i, value in enumerate(values):
            start = self.now - (len(values) - i) * width * 3600
            if value is None:
                widget = Gtk.Label(label='—')
                text = 'no reading'
            else:
                widget = Gtk.ProgressBar(orientation=Gtk.Orientation.VERTICAL, inverted=True,
                                         fraction=(value - low) / (high - low or 1))
                text = _money(value) if money else f'{value:g}%'
            tip = f'{self._stamp(start)} · {text}'
            widget.set_tooltip_text(tip)
            widget.get_accessible().set_name(tip)
            plot.add(widget)
        page.add(plot)
        scale = f'{_money(low)} to {_money(high)}' if money else '0 to 100%'
        change = known[-1] - known[0]
        trend = f'{change:+.2f} USD' if money else f'{change:+g} percentage points'
        _line(page, f'{self.period.get_active_text()} ago → now   ·   Scale {scale}' +
              (f'   ·   Observed change {trend}' if len(known) > 1 else ''))
