import re
from collections.abc import Callable
from pathlib import Path
from typing import Final

from .config import (Config, ConfigError, Document, Json, _merge, default_config, load_config,
                     read_document, validate_config, write_document)
from .paths import config_path, state_dir

_ROUTER: Final = {
    'openrouter_poll_seconds': 'refresh_seconds',
    'burn_alert_dollars_per_minute': 'burn_alert_per_minute',
    'burn_cooldown_seconds': 'cooldown_seconds',
    'baseline_gap_seconds': 'baseline_gap_seconds',
    'rolling_window_seconds': 'rolling_window_seconds',
}
_CODEX: Final = {
    'codex_poll_seconds': 'refresh_seconds',
    'codex_warning_percent': 'warning_percent',
    'codex_critical_percent': 'critical_percent',
    'codex_cooldown_seconds': 'cooldown_seconds',
}


def _preferences(raw: Document, current: Config | None = None) -> Config | None:
    router: Document = {new: raw[old] for old, new in _ROUTER.items() if old in raw}
    codex: Document = {new: raw[old] for old, new in _CODEX.items() if old in raw}
    advanced: Document = {}
    if 'stale_after_failures' in raw:
        advanced['stale_after_failures'] = raw['stale_after_failures']
    if not (router or codex or advanced):
        return None
    draft = default_config() if current is None else current
    _merge(draft, {'providers': {'openrouter': router, 'codex': codex}, 'advanced': advanced})
    return validate_config(draft)


def migrate_settings() -> Config:
    try:
        raw = read_document(Path.home() / '.config/openrouter-lens/config.json')
    except FileNotFoundError:
        raise ConfigError('No legacy settings found') from None
    draft = _preferences(raw, load_config())
    if draft is None:
        raise ConfigError('No compatible legacy settings found')
    return draft


def _timestamp(value: Json) -> float:
    if (type(value) is int or type(value) is float) and 0 <= value < 253402300800:
        return value
    raise ConfigError('Invalid legacy timestamp')


def _counter(value: Json) -> str:
    if isinstance(value, str) and len(value) <= 64 and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', value):
        return value
    raise ConfigError('Invalid legacy counter')


def _daily(raw: Document) -> Document:
    return {'started': _timestamp(raw.get('started')), 'baseline': _counter(raw.get('baseline'))}


def _periods(raw: Document) -> Document:
    fingerprint = raw.get('id')
    if not isinstance(fingerprint, str) or not re.fullmatch(r'[0-9a-f]{16}', fingerprint):
        raise ConfigError('Invalid legacy fingerprint')
    result: Document = {'id': fingerprint, 'last': _counter(raw.get('last'))}
    for period in ('today', 'week', 'month'):
        record = raw.get(period)
        if not isinstance(record, dict):
            raise ConfigError('Invalid legacy period')
        result[period] = {'at': _timestamp(record.get('at')), 'total': _counter(record.get('total'))}
    return result


def _alerts(raw: Document) -> Document:
    result: Document = {}
    for key, record in raw.items():
        if key != 'openrouter-burn' and not re.fullmatch(
            r'codex:[0-9a-f]{16}:(?:exhausted|window:[1-9][0-9]{0,8})', key
        ):
            continue
        if not isinstance(record, dict):
            raise ConfigError('Invalid legacy alert')
        level = record.get('level')
        if type(level) is not int or not 0 <= level <= 3:
            raise ConfigError('Invalid legacy level')
        result[key] = {'level': level, 'last_sent': _timestamp(record.get('last_sent'))}
    return result


def migrate_usage(*, opt_in: bool = False) -> tuple[str, ...]:
    if opt_in is not True:
        return ()
    return _import_files(usage_only=True)


def migrate_legacy(*, opt_in: bool = False) -> tuple[str, ...]:
    """After consent only, import each compatible file independently and return created names.

    Lens used fixed HOME paths even with XDG overrides. Never replace a destination.
    Malformed sources are skipped; unexpected filesystem errors propagate to the caller.
    """
    if opt_in is not True:
        return ()
    return _import_files(usage_only=False)


def _import_files(*, usage_only: bool) -> tuple[str, ...]:
    state = Path.home() / '.local/state/openrouter-lens'
    created: list[str] = []
    files: list[tuple[Path, Path, Callable[[Document], Config | Document | None]]] = [
        (state / 'daily.json', state_dir() / 'daily.json', _daily),
        (state / 'key-periods.json', state_dir() / 'key-periods.json', _periods),
    ]
    if not usage_only:
        files[:0] = [
            (Path.home() / '.config/openrouter-lens/config.json', config_path(), _preferences),
            (state / 'alerts.json', state_dir() / 'alerts.json', _alerts),
        ]
    for source, target, convert in files:
        if target.is_symlink() or target.exists():
            continue
        try:
            data = convert(read_document(source))
        except (FileNotFoundError, ConfigError):
            continue
        if data:
            try:
                write_document(target, data, replace=False)
            except FileExistsError:
                continue
            created.append(target.name)
    return tuple(created)
