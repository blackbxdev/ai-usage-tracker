"""Native read-only view of accepted samples. No provider or browser transport."""

from collections.abc import Callable
from typing import Final

import gi

gi.require_version('Gtk', '3.0')
from gi.repository import Gtk

from ..analytics import STEP, Analytics
from ..analytics.claude import display
from ..analytics.metrics import build_plot, quota_summary, router_summary
from ..analytics.models import Hours, Metric, QuotaMetric
from ..config import Config
from ..providers.openrouter import ACTIVITY, DASHBOARD
from ..readings import LocalTime
from .dashboard import Figures, Trend, comparison, duration, freshness, hourly, label, money, outlook, pace, show

RANGES: Final[tuple[Hours, ...]] = (1, 6, 24, 168, 720)
ACCOUNT: Final[tuple[Metric, ...]] = ('spend', 'balance', 'burn')
QUOTAS: Final[tuple[QuotaMetric, ...]] = ('session', 'weekly')
WINDOW_SECONDS: Final = {'session': 18000, 'weekly': 604800}


class AnalyticsWindow(Gtk.Window):
    def __init__(self, history: Analytics, config: Config, open_url: Callable[[str], None]):
        super().__init__(title='AI Usage Tracker Analytics')
        self.set_default_size(900, 700)
        self.history = history
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, border_width=16)
        self.add(root)
        header = Gtk.Box(spacing=12)
        label(header).set_markup('<big><b>Analytics</b></big>')
        self.status = label(header)
        self.status.set_hexpand(True)
        self.period = Gtk.ComboBoxText()
        self.period.get_accessible().set_name('Chart range')
        for name in ('Last hour', 'Last 6 hours', 'Last 24 hours', 'Last 7 days', 'Last 30 days'):
            self.period.append_text(name)
        self.period.set_active(RANGES.index(24))
        header.add(self.period)
        root.add(header)
        self.tabs = Gtk.Notebook()
        root.pack_start(self.tabs, True, True, 0)
        self.pages: list[Gtk.Box] = []
        for name in ('Overview', 'OpenRouter', 'Codex', 'Claude'):
            scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, border_width=20)
            scroll.add(page)
            self.tabs.append_page(scroll, Gtk.Label(label=name))
            self.pages.append(page)
        overview, router, codex, claude = self.pages
        self.claude_status = label(claude)
        self.claude_history = label(claude)
        self.balance = label(overview)
        self.account = Figures(overview, ('Observed spend', 'Avg. burn', 'Peak burn'))
        self.runway = label(overview)
        self.overview_plot = Trend(overview)
        overview.add(Gtk.Separator())
        self.codex_status = label(overview)
        self.banked = label(overview)
        self.overview_balance = label(overview)
        self.bars = [Gtk.ProgressBar() for _ in QUOTAS]
        self.bar_labels: list[Gtk.Label] = []
        for bar in self.bars:
            self.bar_labels.append(label(overview))
            overview.add(bar)

        self.router_switch = self._switch(router, ACCOUNT)
        self.router_status = label(router)
        self.spending = Figures(router, ('Balance', 'Observed spend', 'Avg. burn'))
        self.prior = label(router)
        self.router_plot = Trend(router)
        self.key = label(router)
        self.key_bar = Gtk.ProgressBar()
        router.add(self.key_bar)
        self.router_time = label(router)
        self.links: list[Gtk.Button] = []
        actions = Gtk.Box(spacing=12)
        for action, title in ((DASHBOARD, 'Dashboard'), (ACTIVITY, 'Daily Activity')):
            button = Gtk.Button(label=title)
            button.get_accessible().set_name(action.label)
            button.connect('clicked', lambda b, url=action.url: open_url(url) if b.get_sensitive() else None)
            self.links.append(button)
            actions.add(button)
        router.add(actions)

        self.quota_switch = self._switch(codex, QUOTAS)
        self.quota_status = label(codex)
        self.allowance = Figures(codex, ('Remaining', 'Resets in', 'Sustainable / h'))
        self.rate = label(codex)
        self.quota_plot = Trend(codex)
        self.forecast = label(codex)
        self.credits = label(codex)
        self.codex_balance = label(codex)
        self.reset_labels = [label(codex) for _ in QUOTAS]
        root.show_all()
        self.period.connect('changed', lambda _: self.refresh(self.config))
        self.refresh(config)

    def _switch(self, page: Gtk.Box, metrics: tuple[Metric, ...]) -> list[Gtk.RadioButton]:
        group = Gtk.Box(halign=Gtk.Align.START)
        group.get_style_context().add_class('linked')
        page.add(group)
        buttons: list[Gtk.RadioButton] = []
        for metric in metrics:
            button = Gtk.RadioButton.new_with_label_from_widget(buttons[0] if buttons else None, metric.title())
            button.set_mode(False)
            group.add(button)
            buttons.append(button)
        for button in buttons:
            button.connect('toggled', lambda b: self.refresh(self.config) if b.get_active() else None)
        return buttons

    def refresh(self, config: Config) -> None:
        self.config = config
        self.local = LocalTime(config)
        self._render(self.history.clock())

    def tick(self) -> None:
        now = self.history.clock()
        if now < self.now or now >= self._forecast_end:
            self._render(now)
            return
        for at in self._readings:
            if freshness(now - at) != freshness(self.now - at):
                self._render(now)
                return
        for reset in self._resets:
            if now >= reset or duration(reset - now) != duration(reset - self.now):
                self._render(now)
                return

    def _render(self, now: float) -> None:
        self.now = now
        self._forecast_end = float('inf')
        self._readings: list[float] = []
        self._resets: list[float] = []
        self.hours = RANGES[self.period.get_active()]
        source = 'Demo · memory only' if self.history.demo else 'Local history'
        self.status.set_text(f'{source} · {self.local.name}  {self.history.warning}'.rstrip())
        self._router(self.config['providers']['openrouter']['enabled'])
        self._codex(self.config['providers']['codex']['enabled'])
        self._claude()

    def _claude(self) -> None:
        if not self.config['providers']['claude']['enabled']:
            self.claude_status.set_text('Claude is disabled.')
            self.claude_history.set_text('')
            return
        history = self.history.claude
        if history.current:
            self._forecast_end = min(self._forecast_end, history.current.deadline(self.now))
        view = display(history.current, self.config, self.now)
        self.claude_status.set_text('\n'.join(line.text for line in view.menu) + '\n' + history.warning)
        rows = ['Claude history · remaining at observation time']
        for row in reversed(history.rows):
            if row.at < self.now - self.hours * 3600 or len(rows) > 100:
                break
            values = [f'{w.left:g}%' if w else '—' for w in row.windows]
            rows.append(f'{self._stamp(row.at)}     5h: {values[0]}     7d: {values[1]}')
        self.claude_history.set_text('\n'.join(rows))

    def _stamp(self, at: float) -> str:
        return self.local.display(at)

    def _router(self, enabled: bool) -> None:
        history = self.history
        for button in self.links:
            button.set_sensitive(enabled and not history.demo)
        ready = enabled and bool(history.router)
        for widget in (self.account, self.runway, self.overview_plot, self.spending, self.prior,
                       self.router_plot, self.key, self.router_time, *self.router_switch):
            show(widget, ready)
        usage = history.usage
        show(self.key_bar, False)
        if not ready:
            message = 'OpenRouter · waiting for the first balance reading.' if enabled else 'OpenRouter is disabled.'
            for widget in (self.balance, self.router_status):
                widget.set_text(message)
                widget.set_tooltip_text(None)
            return
        last = history.router[-1]
        self._readings.append(last.at)
        stamp = self._stamp(last.at)
        updated = freshness(self.now - last.at, usage is None and not history.demo)
        self.balance.set_markup(f'<big><b>OpenRouter balance   {money(last.balance)}</b></big>     {updated}')
        self.balance.set_tooltip_text(stamp)
        self.router_status.set_text(updated)
        self.router_status.set_tooltip_text(stamp)
        self.router_time.set_text('Last provider reading · ' + stamp)
        summary = router_summary(history, self.hours, now=self.now)
        spent, avg, peak = money(summary.spend), hourly(summary.average), hourly(summary.peak)
        self.account.display(spent, avg, peak)
        self.spending.display(money(last.balance), spent, avg)
        self.runway.set_text(outlook(summary))
        self.prior.set_text(f'Peak {peak}   ·   {comparison(summary)}')
        spend = build_plot(history, 'spend', self.hours, now=self.now)
        self.overview_plot.display(spend, self._stamp)
        metric: Metric = next(m for m, b in zip(ACCOUNT, self.router_switch) if b.get_active())
        plot = spend if metric == 'spend' else build_plot(history, metric, self.hours, now=self.now)
        self.router_plot.display(plot, self._stamp)
        if usage is None or not 0 <= self.now - usage.fetched_at <= STEP:
            self.key.set_text('Current key totals unavailable.')
            return
        limit, left = usage.key_limit, usage.key_remaining
        self.key.set_markup(f'<b>Current key</b>   Day {money(usage.key_daily)}   ·   Week {money(usage.key_weekly)}'
                            f'   ·   Month {money(usage.key_monthly)}\nTotal {money(usage.key_usage)}'
                            f'   ·   Limit {money(limit)}   ·   Remaining {money(left)}')
        if limit and left is not None and 0 <= left <= limit:
            self.key_bar.set_fraction(float(left / limit))
            self.key_bar.get_accessible().set_name(f'Key allowance · {100 * left / limit:.1f}% remaining')
            show(self.key_bar, True)

    def _codex(self, enabled: bool) -> None:
        history = self.history
        ready = enabled and bool(history.codex)
        for widget in (self.banked, self.credits, self.overview_balance, self.codex_balance,
                       self.allowance, self.rate, self.quota_plot,
                       self.forecast, *self.quota_switch, *self.bars, *self.bar_labels):
            show(widget, ready)
        if not ready:
            message = 'Codex · waiting for the first allowance reading.' if enabled else 'Codex is disabled.'
            for widget in (self.codex_status, self.quota_status):
                widget.set_text(message)
                widget.set_tooltip_text(None)
            for reset_label in self.reset_labels:
                reset_label.set_text('')
                show(reset_label, False)
            return
        last = history.codex[-1]
        self._readings.append(last.at)
        age = self.now - last.at
        fresh = history.codex_valid and 0 <= age <= STEP
        updated = freshness(age, not history.codex_valid)
        self.codex_status.set_markup(f'<big><b>Codex</b></big>     {updated}')
        self.quota_status.set_text(f'{updated}   ·   {self._stamp(last.at)}')
        self.codex_status.set_tooltip_text(self._stamp(last.at))
        banked = history.banked_resets if fresh else None
        balance = history.codex_balance if fresh else None
        for widget in (self.overview_balance, self.codex_balance):
            widget.set_text(f'Codex credits: {balance or "unavailable"}')
        for widget in (self.banked, self.credits):
            widget.set_text(f'Banked reset credits: {banked if banked is not None else "unavailable"}')
        for i, metric in enumerate(QUOTAS):
            left = last.session if metric == 'session' else last.weekly
            known = history.resets.get(WINDOW_SECONDS[metric])
            expired = known is not None and known <= self.now
            live = fresh and not expired
            summary = quota_summary(history, metric, now=self.now)
            reset = summary.reset_at
            if reset is not None:
                self._resets.append(reset)
            remaining = f'{left:g}%' if left is not None else '—'
            countdown = duration(reset - self.now) if reset is not None else '—'
            name = metric.title()
            exact = f'{name} resets · {self._stamp(reset)}' if reset is not None else ''
            self.reset_labels[i].set_text(exact)
            show(self.reset_labels[i], bool(exact))
            bar = self.bars[i]
            text = f'{name} · {remaining} left' if left is not None else f'{name} · unavailable'
            if not live and left is not None:
                text = f'{name} · Last known: {remaining}'
            if reset is not None:
                text += f'   ·   Resets in {countdown}'
            bar.set_fraction((left or 0) / 100)
            show(bar, live and left is not None)
            self.bar_labels[i].set_text(text)
            self.bar_labels[i].set_tooltip_text(exact or None)
            bar.get_accessible().set_name(text)
            if self.quota_switch[i].get_active():
                rate = summary.sustainable
                self.allowance.display(remaining, countdown, f'{rate:.3g} pts' if rate is not None else '—',
                                       first='Remaining' if live else 'Last known')
                self.allowance.values[1].set_tooltip_text(exact or None)
                self.rate.set_text('Sustainable rate in percentage points per hour until reset.'
                                   if rate is not None else 'No current reset time · pace unavailable')
                if expired:
                    self.rate.set_text('Reset passed · waiting for a new reading')
                if summary.forecast:
                    self._forecast_end = summary.forecast[-1].end
                self.forecast.set_text(pace(summary, self._stamp))
                self.quota_plot.display(build_plot(history, metric, self.hours, now=self.now), self._stamp)
