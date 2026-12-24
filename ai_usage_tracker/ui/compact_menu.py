from ..config import Config
from ..contracts import Snapshot
from ..providers.codex import CodexDisplay, CodexSnapshot, credit_lines
from .fields import PROVIDERS


def compact_rows(key: str, view: Snapshot, config: Config) -> tuple[str, ...]:
    """Keep formatted amounts and local reset times from Readings, including demo snapshots."""
    value = view.strip.text
    lines = tuple(line.text for line in view.menu)
    failed = 'Refresh failed' in lines
    name = PROVIDERS.get(key, key)
    if value == '!' or (failed and value in ('$--.--', '--%')):
        return (f'{name}: Refresh failed' if failed else f'{name}: Unavailable',)
    stale = ' · Stale — refresh failed' if failed else ''
    if key == 'openrouter':
        rows = [f'OpenRouter balance: {value}{stale}']
        if failed:
            return tuple(rows)
        rows.extend(text for text in lines if text.startswith(('Today (', 'Today:')))
        for text in lines:
            if text.startswith(('Rate: ', 'Spend rate: ')):
                rate = text.partition(': ')[2].partition(' · ')[0]
                label = 'High burn rate' if view.strip.highlight else 'Burn rate'
                rows.append(f'{label}: {rate}')
                break
        if any(text.startswith('Key usage (') and text.endswith('(not saved)') for text in lines):
            rows.append('Key usage not saved')
        return tuple(dict.fromkeys(rows))
    if key == 'claude':
        return (name + stale, *(lines or ('Waiting for Claude Code',)))
    if key != 'codex':
        return (f'{name} — {view.strip.description}: {value}{stale}',)

    settings = config['providers']['codex']
    selected = f"{settings['metric'].capitalize()}: {value} remaining{stale}"
    if failed:
        return (name, selected)
    levels = {}
    if isinstance(view, CodexSnapshot) and settings['alerts_enabled']:
        levels = {window.duration: window.level(settings) for window in view.quota.windows}
    windows = []
    for index, text in enumerate(lines):
        if not text.startswith(('Session (5h):', 'Weekly (7d):')):
            continue
        duration = 18000 if text.startswith('Session') else 604800
        status = ('', ' · Low', ' · Critical', ' · Exhausted')[levels.get(duration, 0)]
        # A window can omit its reset. Never borrow the next window's timestamp.
        if index + 1 < len(lines) and lines[index + 1].startswith('Resets:'):
            text += ' · ' + lines[index + 1]
        windows.append(text + status)
    rows = list(dict.fromkeys(windows or [selected]))
    if settings['show_credits'] and isinstance(view, CodexDisplay):
        rows.extend(line.text for line in credit_lines(view.balance, view.banked_resets))
    return (name, *rows)


def shared_warning(text: str) -> bool:
    """AlertMonitor can append the same global warning to both providers."""
    return text.startswith(('Saved alert state is unreadable', 'Cannot save cooldowns',
                            'Notification delivery failed'))
