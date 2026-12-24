"""Editable v1 fields. Only these keys cross the apply boundary."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PROVIDERS = {'openrouter': 'OpenRouter', 'codex': 'Codex', 'claude': 'Claude'}
ORDERS = {key: sorted(PROVIDERS, key=lambda p: p != key) for key in PROVIDERS}
ORDERS.update({key + '-reverse': [first, third, second] for key, (first, second, third) in ORDERS.items()})


@dataclass(frozen=True, slots=True)
class Field:
    label: str
    help: str
    default: bool | int | str | None
    choices: tuple[str, ...] = ()


COMMON = {
    'enabled': Field('Enable monitoring', 'Allow this provider to refresh after saving.', False),
    'alerts_enabled': Field('Provider alerts', 'Also requires desktop notifications to be on.', True),
}
REFRESH = 'Seconds between checks. Longer intervals make fewer requests.'
COOLDOWN = 'Minimum time before repeating an alert, in seconds.'
PRECISION = 'Digits after the decimal point in the strip, from 0 to 8.'
FIELDS = {
    'general': {
        'timezone': Field('Time zone', 'Search by city, choose a time zone or use system to follow your computer.', 'system'),
        'time_format': Field('Clock', 'Choose how menu times are shown.', 'system', ('system', '12h', '24h')),
        'launch_on_login': Field('Start at login', 'Start AI Usage Tracker when you sign in.', False),
        'show_disconnected': Field('Show disconnected providers', 'Keep unavailable providers visible.', True),
    },
    'openrouter': {
        **COMMON,
        'credential_source': Field('Key source', 'Use OPENROUTER_API_KEY from the environment or the system keyring.',
                                   'environment', ('environment', 'keyring')),
        'workspace_id': Field('Workspace ID (optional)', 'Workspace identifier only, never an API key.', None),
        'refresh_seconds': Field('Refresh interval (s)', REFRESH, 30),
        'burn_alert_per_minute': Field('High spend ($/min)', 'Alert above this spending rate.', '1.00'),
        'cooldown_seconds': Field('Alert cooldown (s)', COOLDOWN, 300),
        'rolling_window_seconds': Field('Rolling window (s)', 'Time span for the average spending rate.', 300),
        'baseline_gap_seconds': Field('Reset after gap (s)', 'Ignore spending spikes after long pauses.', 90),
        'decimals': Field('Balance precision', PRECISION, 2),
    },
    'codex': {
        **COMMON,
        'credential_source': Field('Sign-in source', 'Sign in separately with the Codex CLI.', 'cli', ('cli',)),
        'refresh_seconds': Field('Refresh interval (s)', REFRESH, 600),
        'metric': Field('Allowance remaining', 'Which limit to show as a percentage.', 'weekly', ('weekly', 'session')),
        'warning_percent': Field('Warning (%)', 'Warn at this percentage remaining.', 20),
        'critical_percent': Field('Critical (%)', 'Must be lower than the warning level.', 5),
        'cooldown_seconds': Field('Alert cooldown (s)', COOLDOWN, 3600),
        'show_credits': Field('Show credits', 'Show available credits in the panel and menu. '
                                              'Banked resets appear only in the menu.', True),
        'show_models': Field('Show models', 'Include model availability in the menu.', False),
        'decimals': Field('Percentage precision', PRECISION, 0),
    },
    'claude': {
        'enabled': COMMON['enabled'],
        'metric': Field('Allowance remaining', 'Session (5h) or weekly (7d).', 'session', ('session', 'weekly')),
        'refresh_seconds': Field('Local check interval (s)', 'Read the latest status line without contacting Claude.', 15),
        'alerts_enabled': Field('Low quota alerts', 'Warn once per window reset. Requires desktop notifications.', False),
        'warning_percent': Field('Warning (%)', 'Warn at or below this percentage remaining.', 20),
        'decimals': Field('Percentage precision', PRECISION, 0),
    },
    'appearance': {
        'order': Field('Provider order', 'Left to right.', 'openrouter', tuple(ORDERS)),
        'show_icons': Field('Show icons', 'Hide icons to save panel space.', True),
        'font_size': Field('Text size (px)', 'Save 1–128 px. The strip renders text at up to 22 px.', 12),
        'icon_size': Field('Icon size (px)', 'Save 1–256 px. The strip renders icons at up to 22 px.', 16),
        'icon_gap': Field('Icon spacing (px)', 'Space between an icon and its value.', 5),
        'provider_gap': Field('Provider spacing (px)', 'Space between providers.', 12),
        'highlight_burn': Field('Highlight high spend', 'Turn the balance amber during high spend.', True),
    },
    'notifications': {
        'enabled': Field('Desktop notifications', 'Turn off to silence all provider alerts.', True),
        'recovery': Field('Recovery notifications', 'Notify when usage returns to normal.', True),
    },
    'updates': {
        'automatic': Field('Check automatically', 'Check GitHub for updates on the saved channel.', True),
        'channel': Field('Update channel', 'Save to change the feed. Beta builds may be unstable.', 'stable', ('stable', 'beta')),
        'interval_hours': Field('Stable interval (hours)', 'Time between stable checks.', 24, ('12', '24', '48')),
        'beta_hours': Field('Beta interval (hours)', 'Time between beta checks.', 1, ('1', '6', '12', '24')),
        'notify': Field('Notify me about updates', 'Also requires desktop notifications to be on.', True),
    },
    'advanced': {
        'stale_after_failures': Field('Failures before stale', 'Replace a value with ! after this many failed checks.', 3),
    },
}


def section(data: dict, group: str) -> dict:
    return data['providers'][group] if group in PROVIDERS else data[group]


def snapshot(current: dict) -> dict:
    if current.get('version') != 1:
        raise ValueError('Expected AI Usage Tracker settings version 1')
    data = {'version': 1, 'providers': {}}
    for group, fields in FIELDS.items():
        if group == 'updates' and group not in current:
            continue
        source = current['providers'].get(group, {}) if group in PROVIDERS else current[group]
        target = data['providers'] if group in PROVIDERS else data
        target[group] = {key: source.get(key, field.default) for key, field in fields.items()}
    data['appearance']['order'] = list(current['appearance'].get('order', PROVIDERS))
    paths = current['appearance'].get('icon_paths', {})
    data['appearance']['icon_paths'] = {key: paths.get(key) for key in PROVIDERS}
    return data


def parse_entry(key: str, text: str) -> str | int | float | None:
    value = text.strip()
    if key == 'timezone':
        if value != 'system':
            try:
                ZoneInfo(value)
            except (ValueError, OSError, ZoneInfoNotFoundError) as exc:
                raise ValueError('Use system or an IANA time zone such as Europe/Paris.') from exc
        return value
    if key == 'workspace_id':
        if value.lower().startswith('sk-') or not re.fullmatch(r'[a-zA-Z0-9_-]{0,128}', value):
            raise ValueError('Enter only a workspace ID or leave blank.')
        return value or None
    if key == 'burn_alert_per_minute':
        if len(value) > 64 or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', value) or Decimal(value) <= 0:
            raise ValueError('Enter a positive dollar amount such as 1.00.')
        return value
    if key in ('warning_percent', 'critical_percent'):
        if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', value) or not 0 <= float(value) <= 100:
            raise ValueError('Enter a percentage from 0 to 100.')
        return float(value) if '.' in value else int(value)
    low, high = {
        'font_size': (1, 128), 'icon_size': (1, 256), 'icon_gap': (0, 256), 'provider_gap': (0, 256),
        'decimals': (0, 8),
    }.get(key, (1, 2_147_483))
    if not value.isdecimal() or not low <= int(value) <= high:
        raise ValueError(f'Enter a whole number from {low} to {high}.')
    return int(value)
