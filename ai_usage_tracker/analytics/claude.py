from pathlib import Path

from ..config import Config, ConfigError, Document, read_document, write_document
from ..contracts import MenuLine, StripValue
from ..notifications import Alert
from ..providers.claude import ClaudeSnapshot, Observation, WINDOWS, parse
from ..readings import LocalTime


def display(sample: Observation | None, config: Config, now: float) -> ClaudeSnapshot:
    prefs = config['providers']['claude']
    local = LocalTime(config)
    text = '--%'
    metric = prefs['metric']
    if not sample:
        return ClaudeSnapshot(StripValue(text, 'Waiting for Claude Code'),
                              (MenuLine('Waiting for Claude Code · See Settings → Providers → Claude'),),
                              observation=None)
    fresh = sample.fresh(now)
    lines = [MenuLine(('Observed: ' if fresh else 'Stale · Last observed: ') + local.display(sample.at))]
    for index, ((_, name), window) in enumerate(zip(WINDOWS, sample.windows)):
        if not window:
            detail = 'Unavailable'
        elif now >= window.reset:
            detail = 'Reset passed · waiting for activity'
        else:
            value = f"{window.left:.{prefs['decimals']}f}%"
            if fresh and index == int(metric == 'weekly'):
                text = value
            detail = (f'{value} remaining' if fresh else f'Last known: {value}') + ' · Resets: ' + local.display(window.reset)
        lines.append(MenuLine(f'{name}: {detail}'))
    return ClaudeSnapshot(StripValue(text, f'{metric.title()} remaining' if fresh else 'Stale'),
                          tuple(lines), observation=sample)


class ClaudeHistory:
    def __init__(self, path: Path | None):
        self.path = path
        self.rows: list[Observation] = []
        self.low_resets: dict[str, set[int]] = {key: set() for key, _ in WINDOWS}
        self.legacy = False
        self.current: Observation | None = None
        self.warning = ''
        self.loaded = False

    def load(self, now: float) -> None:
        self.loaded = True
        if not self.path:
            return
        try:
            saved = read_document(self.path)
            self.legacy = 'low_resets' not in saved
            resets = saved.get('low_resets', {})
            if not isinstance(resets, dict):
                raise ConfigError('Invalid Claude resets')
            for key, active in self.low_resets.items():
                values = resets.get(key, [])
                if not isinstance(values, list):
                    raise ConfigError('Invalid Claude reset list')
                for reset in values:
                    if type(reset) is not int or not 0 < reset < 100_000_000_000:
                        raise ConfigError('Invalid Claude reset')
                    if reset > now:
                        active.add(reset)
            rows = saved.get('observations')
            if not isinstance(rows, list):
                raise ConfigError('Invalid observations')
            for item in rows:
                row = parse(item, now)
                if not row or (self.rows and row.at <= self.rows[-1].at):
                    raise ConfigError('Invalid observation')
                if now - row.at <= 30 * 86400:
                    self.rows.append(row)
        except FileNotFoundError:
            return
        except (OSError, ConfigError):
            self.warning = 'Claude history unreadable · saving and alerts paused'

    def accept(self, sample: Observation | None, config: Config, now: float) -> list[Alert]:
        settings = config['providers']['claude']
        if not settings['enabled']:
            return []
        if not self.loaded:
            self.load(now)
        self.current = sample
        if not sample or not sample.fresh(now) or (self.rows and self.rows[-1].at >= sample.at):
            return []
        threshold = settings['warning_percent']
        if self.legacy:
            for row in self.rows:
                for (key, _), window in zip(WINDOWS, row.windows):
                    if window and window.left <= threshold and window.reset > now:
                        self.low_resets[key].add(window.reset)
            self.legacy = False
        alerts = []
        for (key, name), window in zip(WINDOWS, sample.windows):
            active = self.low_resets[key] = {reset for reset in self.low_resets[key] if reset > now}
            if not window or window.reset <= now or window.left > threshold:
                continue
            if window.reset not in active:
                active.add(window.reset)
                alerts.append(Alert(f'Claude: {name} low', f'{window.left:g}% remaining.'))
        if not any(w and w.reset > now for w in sample.windows):
            return []
        self.rows = [r for r in self.rows[-1999:] if now - r.at <= 30 * 86400] + [sample]
        if not self.path or self.warning:
            return []
        try:
            saved: Document = {
                'observations': [row.document() for row in self.rows],
                'low_resets': {key: [reset for reset in sorted(values)] for key, values in self.low_resets.items()},
            }
            write_document(self.path, saved, replace=True)
        except (OSError, ConfigError):
            self.warning = 'Cannot save Claude history · alerts paused'
            return []
        return alerts if settings['alerts_enabled'] and config['notifications']['enabled'] else []
