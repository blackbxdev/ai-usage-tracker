"""Version 1 preferences. Only missing files fall back to defaults."""

import json
import os
import re
import stat
import sys
from decimal import Decimal
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import NamedTemporaryFile
from typing import Final, TypeGuard, TypedDict
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .paths import config_path

type Json = str | int | float | bool | None | list[Json] | Document
type Document = dict[str, Json]


class Provider(TypedDict):
    enabled: bool
    refresh_seconds: int
    alerts_enabled: bool
    credential_source: str
    cooldown_seconds: int
    decimals: int


class OpenRouter(Provider):
    workspace_id: str | None
    burn_alert_per_minute: str
    rolling_window_seconds: int
    baseline_gap_seconds: int


class Codex(Provider):
    metric: str
    warning_percent: float
    critical_percent: float
    show_credits: bool
    show_models: bool


class Claude(TypedDict):
    enabled: bool
    refresh_seconds: int
    alerts_enabled: bool
    metric: str
    warning_percent: float
    decimals: int


class Providers(TypedDict):
    claude: Claude
    openrouter: OpenRouter
    codex: Codex


class Appearance(TypedDict):
    icon_paths: dict[str, str | None]
    font_size: int
    icon_size: int
    icon_gap: int
    provider_gap: int
    show_icons: bool
    order: list[str]
    highlight_burn: bool


class Updates(TypedDict):
    automatic: bool
    notify: bool
    interval_hours: int
    channel: str
    beta_hours: int


class Config(TypedDict):
    version: int
    general: dict[str, str | bool]
    appearance: Appearance
    notifications: dict[str, bool]
    updates: Updates
    providers: Providers
    advanced: dict[str, int]


class ConfigError(ValueError):
    """Invalid settings or JSON. Messages never include input values."""


def default_config() -> Config:
    """Return independent, editable settings with no providers enabled."""
    return {
        'version': 1,
        'general': {'timezone': 'system', 'time_format': 'system', 'launch_on_login': False,
                    'show_disconnected': True},
        'appearance': {'font_size': 12, 'icon_size': 16, 'icon_gap': 5, 'provider_gap': 12,
                       'show_icons': True, 'order': ['openrouter', 'codex', 'claude'], 'highlight_burn': True,
                       'icon_paths': {'openrouter': None, 'codex': None, 'claude': None}},
        'notifications': {'enabled': True, 'recovery': True},
        'updates': {'automatic': True, 'notify': True, 'interval_hours': 24, 'channel': 'stable', 'beta_hours': 1},
        'providers': {
            'claude': {'enabled': False, 'refresh_seconds': 15, 'alerts_enabled': False,
                       'metric': 'session', 'warning_percent': 20, 'decimals': 0},
            'openrouter': {
                'enabled': False, 'refresh_seconds': 30, 'alerts_enabled': True,
                'workspace_id': None, 'credential_source': 'environment',
                'burn_alert_per_minute': '1.00', 'cooldown_seconds': 300,
                'rolling_window_seconds': 300, 'baseline_gap_seconds': 90, 'decimals': 2,
            },
            'codex': {
                'enabled': False, 'refresh_seconds': 600, 'alerts_enabled': True,
                'credential_source': 'cli', 'metric': 'weekly', 'warning_percent': 20,
                'critical_percent': 5, 'cooldown_seconds': 3600, 'show_credits': True,
                'show_models': False, 'decimals': 0,
            },
        },
        'advanced': {'stale_after_failures': 3},
    }


_CHOICES: Final = {
    'updates.channel': ('stable', 'beta'),
    'general.time_format': ('system', '12h', '24h'),
    'providers.openrouter.credential_source': ('environment', 'keyring'),
    'providers.codex.credential_source': ('cli',),
    'providers.codex.metric': ('weekly', 'session'),
    'providers.claude.metric': ('weekly', 'session'),
}
_BOUNDS: Final = {'font_size': (1, 128), 'icon_size': (1, 256), 'icon_gap': (0, 256),
                  'provider_gap': (0, 256), 'decimals': (0, 8)}


def valid_icon_path(value: str) -> bool:
    if not 0 < len(value) <= 4096 or not value.isprintable():
        return False
    if sys.platform == 'win32':
        path = PureWindowsPath(value)
        if not re.fullmatch(r'[A-Za-z]:', path.drive) or not path.is_absolute():
            return False
        if not value.lower().endswith('.png') or path.suffix.lower() != '.png':
            return False
        return all(not part.endswith((' ', '.')) and not re.search(r'[<>:"|?*]', part)
                   and not re.fullmatch(r'CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]',
                                        part.partition('.')[0].rstrip().upper()) for part in path.parts[1:])
    posix = PurePosixPath(value)
    return (value.startswith('/') and not value.startswith('//') and '..' not in posix.parts
            and posix.suffix.lower() == '.png')


def _check(path: str, value: Json, default: Json) -> None:
    key = path.rsplit('.', 1)[-1]
    match key:
        case 'beta_hours':
            valid = type(value) is int and value in (1, 6, 12, 24)
        case 'interval_hours':
            valid = type(value) is int and value in (12, 24, 48)
        case _ if path.startswith('appearance.icon_paths.'):
            valid = value is None or (isinstance(value, str) and valid_icon_path(value))
        case 'workspace_id':
            valid = value is None or (isinstance(value, str) and not value.startswith('sk-')
                                      and re.fullmatch(r'[A-Za-z0-9_-]{0,128}', value))
        case 'timezone':
            if not isinstance(value, str) or not value.isascii() or not 0 < len(value) <= 128:
                raise ConfigError('Invalid timezone')
            valid = True
            if value != 'system':
                try:
                    ZoneInfo(value)
                except (ZoneInfoNotFoundError, ValueError, OSError):
                    valid = False
        case 'order':
            valid = (isinstance(value, list) and all(isinstance(k, str) for k in value)
                     and sorted(map(str, value)) in (['codex', 'openrouter'], ['claude', 'codex', 'openrouter']))
        case 'burn_alert_per_minute':
            valid = (isinstance(value, str) and len(value) <= 64
                     and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', value) and Decimal(value) > 0)
        case 'warning_percent' | 'critical_percent':
            valid = (type(value) is int or type(value) is float) and 0 <= value <= 100
        case _ if path in _CHOICES:
            valid = value in _CHOICES[path]
        case _ if isinstance(default, bool):
            valid = type(value) is bool
        case _:
            low, high = _BOUNDS.get(key, (1, 2_147_483))  # milliseconds fit a signed timer
            valid = type(value) is int and low <= value <= high
    if not valid:
        raise ConfigError(f'Invalid setting: {path}')


def _document(value: Json | Config) -> TypeGuard[Document]:
    return isinstance(value, dict)


def _merge(target: Document | Config, raw: Json | Config, prefix: str = '') -> None:
    if not _document(target) or not _document(raw) or raw.keys() - target.keys():
        raise ConfigError('Expected an object containing only known settings')
    for key, value in raw.items():
        default = target[key]
        path = prefix + key
        if isinstance(default, dict):
            _merge(default, value, path + '.')
        else:
            _check(path, value, default)
            target[key] = value.copy() if isinstance(value, list) else value


def validate_config(data: Config | Document) -> Config:
    """Require an explicit v1 and fill omitted settings without changing the caller."""
    if not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1:
        raise ConfigError('Expected config version 1')
    result = default_config()
    _merge(result, data)
    if 'claude' not in result['appearance']['order']:
        result['appearance']['order'].append('claude')
    router = result['providers']['openrouter']
    codex = result['providers']['codex']
    if router['baseline_gap_seconds'] <= router['refresh_seconds']:
        raise ConfigError('Baseline gap must exceed OpenRouter refresh interval')
    if codex['critical_percent'] >= codex['warning_percent']:
        raise ConfigError('Critical percentage must be below warning percentage')
    return result


def _unique(pairs: list[tuple[str, Json]]) -> Document:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ConfigError('Duplicate JSON field')
    return result


def read_document(path: Path) -> Document:
    """Only read small regular files, never a linked app directory or file."""
    if path.parent.is_symlink() or path.parent.is_junction():
        raise ConfigError('Expected a real app directory')
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_junction():
        raise ConfigError('Expected a regular file')
    flags = os.O_BINARY if os.name == 'nt' else os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, os.O_RDONLY | flags), 'rb') as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ConfigError('File changed while opening')
        raw = stream.read(1_048_577)
    if len(raw) > 1_048_576:
        raise ConfigError('JSON file too large')
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ConfigError('Invalid JSON') from None
    if not isinstance(data, dict):
        raise ConfigError('Expected a JSON object')
    return data


def write_document(path: Path, data: Config | Document, *, replace: bool) -> None:
    """Publish a complete private file; hard-link creation cannot clobber a concurrent writer."""
    path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    if path.parent.is_symlink() or path.parent.is_junction():
        raise ConfigError('Expected a real app directory')
    stream = NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False)
    try:
        with stream:
            json.dump(data, stream, indent=2, allow_nan=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(stream.name, path)
        else:
            os.link(stream.name, path)
    finally:
        Path(stream.name).unlink(missing_ok=True)


def load_config() -> Config:
    try:
        data = read_document(config_path())
    except FileNotFoundError:
        return default_config()
    return validate_config(data)


def save_config(data: Config | Document) -> None:
    write_document(config_path(), validate_config(data), replace=True)
