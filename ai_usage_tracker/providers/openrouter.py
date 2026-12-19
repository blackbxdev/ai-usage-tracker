import hashlib
import http.client
import json
import re
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal, DecimalException
from typing import Final, Literal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..contracts import LinkAction, MenuLine, Settings, Snapshot, StripValue

type KeySupplier = Callable[[Literal['environment', 'keyring']], str | None]
_MAX_BYTES: Final = 256 * 1024
DASHBOARD: Final = LinkAction('Open OpenRouter Dashboard', 'https://openrouter.ai/settings/credits')
ACTIVITY: Final = LinkAction('Open OpenRouter Daily Activity',
                             'https://openrouter.ai/workspaces/default/activity?date_preset=today')


class OpenRouterError(Exception):
    pass


def activity_url(timezone: str = 'system', workspace_id: str | None = None, *, now: datetime | None = None) -> str:
    """Resolve ACTIVITY on activation with current settings, not at poll or menu creation."""
    workspace = workspace_id or 'default'
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', workspace) or workspace.startswith('sk-'):
        raise OpenRouterError('Invalid workspace')
    instant = now or datetime.now(UTC)
    if instant.utcoffset() is None:
        raise OpenRouterError('Expected an aware clock')
    try:
        zone = None if timezone == 'system' else ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise OpenRouterError('Invalid timezone') from None
    today = instant.astimezone(zone).date()
    # For system time, convert each naive midnight separately to pick up offset changes.
    midnight = datetime.combine(today, datetime.min.time(), tzinfo=zone)
    start = midnight.astimezone(UTC)
    end = (midnight + timedelta(days=1)).astimezone(UTC) - timedelta(milliseconds=1)
    query = urlencode({'date_preset': 'today', 'start_date': start.isoformat().replace('+00:00', 'Z'),
                       'end_date': end.isoformat(timespec='milliseconds').replace('+00:00', 'Z')})
    return f'https://openrouter.ai/workspaces/{workspace}/activity?{query}'


@dataclass(frozen=True, slots=True, repr=False)
class OpenRouterUsage:
    balance: Decimal
    total_usage: Decimal
    key_remaining: Decimal | None
    key_limit: Decimal | None
    key_usage: Decimal | None
    key_daily: Decimal | None
    key_weekly: Decimal | None
    key_monthly: Decimal | None
    key_id: str
    fetched_at: float


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenRouterSnapshot(Snapshot):
    usage: OpenRouterUsage = field(repr=False)


def _read(endpoint: Literal['credits', 'key'], key: str) -> Settings:
    headers = {'Authorization': f'Bearer {key}', 'Accept': 'application/json'}
    with closing(http.client.HTTPSConnection('openrouter.ai', timeout=10)) as connection:
        connection.request('GET', '/api/v1/' + endpoint, headers=headers)
        with connection.getresponse() as response:
            if response.status != 200:
                raise OpenRouterError('OpenRouter request failed')
            body = response.read(_MAX_BYTES + 1)
    if len(body) > _MAX_BYTES:
        raise OpenRouterError('OpenRouter response too large')
    payload = json.loads(body.decode('utf-8'), parse_float=Decimal, parse_int=Decimal)
    if not isinstance(payload, dict) or not isinstance(payload.get('data'), dict):
        raise OpenRouterError('Invalid OpenRouter response')
    return payload['data']


def _amount(value: object) -> Decimal:
    if isinstance(value, str) and re.fullmatch(r'-?[0-9]{1,32}(?:\.[0-9]{1,32})?', value):
        value = Decimal(value)
    if not isinstance(value, Decimal) or not value.is_finite() or abs(value.adjusted()) > 32:
        raise OpenRouterError('Invalid OpenRouter amount')
    return value


def _usage(key: str, clock: Callable[[], float]) -> OpenRouterUsage:
    credits = _read('credits', key)
    total = _amount(credits.get('total_usage'))
    balance = _amount(credits.get('total_credits')) - total
    metrics = _read('key', key)

    def optional(name: str) -> Decimal | None:
        value = metrics.get(name)
        return None if value is None else _amount(value)

    return OpenRouterUsage(
        balance=balance, total_usage=total, key_limit=optional('limit'),
        key_remaining=optional('limit_remaining'), key_usage=optional('usage'),
        key_daily=optional('usage_daily'), key_weekly=optional('usage_weekly'),
        key_monthly=optional('usage_monthly'), fetched_at=clock(),
        key_id=hashlib.sha256(key.encode()).hexdigest()[:16],
    )


def _snapshot(usage: OpenRouterUsage, decimals: int) -> OpenRouterSnapshot:
    def money(value: Decimal | None) -> str:
        return 'unavailable' if value is None else f'${value:.{decimals}f}'

    balance = money(usage.balance)
    remaining = 'unlimited'
    if usage.key_limit is not None or usage.key_remaining is not None:
        remaining = f'{money(usage.key_remaining)} of {money(usage.key_limit)}'
    lines = [MenuLine('OpenRouter'), MenuLine(f'Balance: {balance}'),
             MenuLine(f'Key remaining: {remaining}'), MenuLine(f'Key usage: {money(usage.key_usage)}')]
    if any(v is not None for v in (usage.key_daily, usage.key_weekly, usage.key_monthly)):
        lines.append(MenuLine(f'Key usage (UTC): today {money(usage.key_daily)} · '
                              f'week {money(usage.key_weekly)} · month {money(usage.key_monthly)}'))
    return OpenRouterSnapshot(strip=StripValue(balance, 'OpenRouter balance'), menu=tuple(lines),
                              links=(DASHBOARD, ACTIVITY), usage=usage)


class OpenRouterProvider:
    provider_id = 'openrouter'
    placeholder = StripValue('$--.--', 'Waiting for OpenRouter')

    def __init__(self, key_supplier: KeySupplier, *, clock: Callable[[], float] = time.time) -> None:
        self._key_supplier = key_supplier
        self._clock = clock

    def poll(self, settings: Settings) -> OpenRouterSnapshot:
        source = settings.get('credential_source')
        decimals = settings.get('decimals', 2)
        if settings.get('enabled') is not True or source not in ('environment', 'keyring'):
            raise OpenRouterError('OpenRouter access not enabled')
        if type(decimals) is not int or not 0 <= decimals <= 8:
            raise OpenRouterError('Invalid decimal places')
        try:
            key = self._key_supplier(source)
        except Exception:
            raise OpenRouterError('OpenRouter key unavailable') from None
        if not isinstance(key, str) or not re.fullmatch(r'[!-~]{1,1024}', key):
            raise OpenRouterError('OpenRouter key unavailable')
        try:
            usage = _usage(key, self._clock)
        except (http.client.HTTPException, OSError, RuntimeError, ValueError, DecimalException):
            raise OpenRouterError('OpenRouter refresh failed') from None
        return _snapshot(usage, decimals)
