from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from .config import Config, ConfigError, Document, read_document, write_document
from .contracts import MenuLine, Snapshot
from .monitoring import Spending
from .notifications import Alert, AlertMonitor
from .paths import state_dir
from .providers.codex import CodexSnapshot
from .providers.openrouter import OpenRouterSnapshot, OpenRouterUsage
from .timestamps import format_timestamp


class LocalTime:
    def __init__(self, data: Config) -> None:
        self.name = str(data['general']['timezone'])
        self.zone = None if self.name == 'system' else ZoneInfo(self.name)
        self.clock = str(data['general']['time_format'])

    def at(self, stamp: float) -> datetime:
        return datetime.fromtimestamp(stamp, self.zone)

    def display(self, stamp: float) -> str:
        return format_timestamp(self.at(stamp), self.clock)

    def updated(self, stamp: float) -> MenuLine:
        return MenuLine(f'Updated: {self.display(stamp)} ({self.name})')

    def codex_menu(self, sample: Snapshot) -> Snapshot:
        if not isinstance(sample, CodexSnapshot):
            return sample
        lines = list(sample.menu)
        for index, reset in sample.resets:
            lines[index] = MenuLine('Resets: ' + self.display(reset))
        updated = self.updated(sample.quota.fetched_at)
        for index, line in enumerate(lines):
            if line.text.startswith('Updated:'):
                lines[index] = updated
                break
        else:
            lines.append(updated)
        return replace(sample, menu=tuple(lines))


def _counter(value: object) -> Decimal:
    if isinstance(value, str) and len(value) <= 80:
        try:
            number = Decimal(value)
            if number.is_finite() and number >= 0 and abs(number.adjusted()) <= 64:
                return number
        except InvalidOperation:
            pass
    raise ValueError('Invalid usage counter')


class Totals:
    def __init__(self) -> None:
        self.records: dict[str, Document] = {}

    def _load(self, name: str) -> Document:
        if name not in self.records:
            try:
                self.records[name] = read_document(state_dir() / name)
            except (OSError, ConfigError):
                self.records[name] = {}
        return self.records[name]

    def _save(self, name: str, data: Document) -> str:
        self.records[name] = data
        try:
            write_document(state_dir() / name, data, replace=True)
        except (ConfigError, OSError):
            return ' (not saved)'
        return ''

    def observe(self, usage: OpenRouterUsage, local: LocalTime, digits: int) -> list[MenuLine]:
        today = local.at(usage.fetched_at).date()

        def baseline(record: object, start: date, total: Decimal) -> tuple[float, Decimal]:
            if isinstance(record, dict):
                try:
                    at = record.get('at', record.get('started'))
                    initial = _counter(record.get('total', record.get('baseline')))
                    last = _counter(record.get('last', str(initial)))
                    if ((type(at) is float or type(at) is int) and 0 <= at <= usage.fetched_at
                            and start <= local.at(at).date() and initial <= last <= total):
                        return at, initial
                except (ValueError, OverflowError, OSError):
                    pass
            return usage.fetched_at, total

        daily = self._load('daily.json')
        if daily.get('id', usage.key_id) != usage.key_id:
            daily = {}
        at, first = baseline(daily, today, usage.total_usage)
        note = self._save('daily.json', {'started': at, 'baseline': str(first), 'id': usage.key_id,
                                         'last': str(usage.total_usage)})
        lines = [MenuLine(f'Today ({local.name}): ${usage.total_usage - first:.{digits}f} '
                          f'(since {local.display(at)}){note}')]
        total = usage.key_usage
        if total is None:
            return [*lines, MenuLine('Local key usage unavailable')]
        previous = self._load('key-periods.json')
        try:
            if previous.get('id') != usage.key_id or _counter(previous.get('last')) > total:
                previous = {}
        except ValueError:
            previous = {}
        state: Document = {'id': usage.key_id, 'last': str(total)}
        labels = []
        for name, start in [('today', today), ('week', today - timedelta(days=today.weekday())),
                            ('month', today.replace(day=1))]:
            stamp, initial = baseline(previous.get(name), start, total)
            state[name] = {'at': stamp, 'total': str(initial)}
            began = local.at(stamp)
            partial = initial and (began.date() != start or began.hour or began.minute)
            labels.append(f'{name} ${total - initial:.{digits}f}' + ('*' if partial else ''))
        note = self._save('key-periods.json', state)
        lines.append(MenuLine(f'Key usage ({local.name}): ' + ' · '.join(labels) + note))
        if any('*' in label for label in labels):
            lines.append(MenuLine('* Partial period, measured from first check'))
        return lines


class Readings:
    def __init__(self, deliver: Callable[[Alert], None]) -> None:
        self.monitor = AlertMonitor(deliver)
        self.totals = Totals()

    def accept(self, sample: Snapshot, data: Config) -> Snapshot:
        local = LocalTime(data)
        lines = list(sample.menu)
        strip = sample.strip
        if isinstance(sample, CodexSnapshot):
            self.monitor(sample.quota, data)
            lines = list(local.codex_menu(sample).menu)
        elif isinstance(sample, OpenRouterSnapshot):
            usage = sample.usage
            stamp = usage.fetched_at
            prefs = data['providers']['openrouter']
            burn = self.monitor(Spending(stamp, usage.total_usage, usage.balance, usage.key_id), data)
            if burn:
                strip = replace(strip, highlight=burn.per_minute >= Decimal(prefs['burn_alert_per_minute']))
                lines.extend([MenuLine(f'Spent since last check: ${burn.spent:.2f}'),
                              MenuLine(f'Rate: ${burn.per_minute:.2f}/min · rolling ${burn.rolling_per_minute:.2f}/min')])
            lines.extend(self.totals.observe(usage, local, prefs['decimals']))
            lines.append(local.updated(stamp))
        else:
            return sample
        if self.monitor.warning:
            lines.append(MenuLine(self.monitor.warning))
        return replace(sample, strip=strip, menu=tuple(lines))
