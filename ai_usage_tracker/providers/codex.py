import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from time import time

from ai_usage_tracker.contracts import MenuLine, Settings, Snapshot, StripValue
from ai_usage_tracker.monitoring import Quota, Window
from ai_usage_tracker.timestamps import format_timestamp

from .codex_stdio import CodexError, Message, read_limits

_WINDOWS = {300: ('session', 'Session (5h)'), 10080: ('weekly', 'Weekly (7d)')}


def _quota_scope(result: Message) -> str:
    """Unidentified readings share one fallback cooldown, separate from known accounts."""
    account = result.get('accountId')
    if not isinstance(account, str) or not account.strip() or not account.isprintable():
        return 'codex-unidentified'
    return hashlib.sha256(b'codex-account:' + account.encode()).hexdigest()[:16]


def _bucket(result: Message) -> Message:
    buckets = result.get('rateLimitsByLimitId')
    limits = result.get('rateLimits')
    if isinstance(buckets, dict) and 'codex' in buckets:
        limits = buckets['codex']
    if not isinstance(limits, dict) or limits.get('limitId') not in (None, 'codex'):
        raise CodexError
    return limits


def _banked_resets(result: Message) -> int | None:
    resets = result.get('rateLimitResetCredits')
    if isinstance(resets, dict):
        count = resets.get('availableCount')
        if type(count) is int and 0 <= count <= 2**63 - 1:
            return count
    return None


def _balance(limits: Message) -> str | None:
    credits = limits.get('credits')
    if isinstance(credits, dict):
        balance = credits.get('balance')
        if credits.get('unlimited') is True:
            return 'unlimited'
        if isinstance(balance, str) and re.fullmatch(r'[0-9]{1,24}(?:\.[0-9]{1,24})?', balance):
            return f'{Decimal(balance):,.0f}'
    return None


def credit_lines(balance: str | None, banked: int | None) -> list[MenuLine]:
    lines: list[MenuLine] = []
    if balance is not None:
        suffix = '' if balance == 'unlimited' else ' (not USD)'
        lines.append(MenuLine(f'Codex credits: {balance}{suffix}'))
    if banked is not None:
        lines.append(MenuLine(f'Banked reset credits: {banked}'))
    return lines


@dataclass(frozen=True, slots=True, kw_only=True)
class CodexDisplay(Snapshot):
    balance: str | None = field(default=None, repr=False)
    banked_resets: int | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class CodexSnapshot(CodexDisplay):
    quota: Quota = field(repr=False)
    resets: tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class CodexProvider:
    executable: str = 'codex'
    timeout: float = 10.0
    search_path: str = ''
    provider_id = 'codex'
    placeholder = StripValue('--%', 'Codex allowance remaining unavailable')

    def poll(self, settings: Settings) -> CodexSnapshot:
        if settings.get('enabled') is not True or settings.get('credential_source') != 'cli':
            raise CodexError
        metric = settings.get('metric', 'weekly')
        precision = settings.get('decimals', 0)
        if metric not in ('weekly', 'session') or type(precision) is not int or not 0 <= precision <= 8:
            raise CodexError
        if not 0 < self.timeout <= 60:
            raise CodexError
        result = read_limits(self.executable, self.timeout, self.search_path)
        limits = _bucket(result)
        windows: list[Window] = []
        resets: list[tuple[int, int]] = []
        lines: list[MenuLine] = []
        selected = None
        for key in ('primary', 'secondary'):
            window = limits.get(key)
            if not isinstance(window, dict):
                continue
            duration = window.get('windowDurationMins')
            if type(duration) is not int or duration not in _WINDOWS:
                continue
            name, label = _WINDOWS[duration]
            used = window.get('usedPercent')
            if type(used) is not int or not 0 <= used <= 100:
                raise CodexError
            remaining = 100 - used
            windows.append(Window(duration * 60, remaining))
            if name == metric:
                if selected is not None:
                    raise CodexError
                selected = f'{remaining:.{precision}f}%'
            lines.append(MenuLine(f'{label}: {remaining}% remaining'))
            reset = window.get('resetsAt')
            if type(reset) is int and 0 < reset < 253402214400:
                resets.append((len(lines), reset))
                lines.append(MenuLine('Resets: ' + format_timestamp(datetime.fromtimestamp(reset))))
        if selected is None:
            raise CodexError
        banked = _banked_resets(result)
        balance = _balance(limits)
        if settings.get('show_credits') is True:
            lines.extend(credit_lines(balance, banked))
        strip = StripValue(selected, f'Codex {metric} allowance remaining: {selected}')
        quota = Quota(time(), _quota_scope(result), tuple(windows))
        return CodexSnapshot(strip, tuple(lines), quota=quota, resets=tuple(resets),
                             balance=balance, banked_resets=banked)
