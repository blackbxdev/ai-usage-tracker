"""Draft boundary shared by Welcome and Settings. No desktop imports."""

from collections.abc import Mapping
from copy import deepcopy

from .. import config, credentials, portable
from ..providers.codex import CodexProvider
from ..providers.openrouter import OpenRouterProvider

MODES = {'win32': ('single', 'providers'), 'darwin': ('full', 'compact')}
NAMES = {'openrouter': 'OpenRouter', 'codex': 'Codex', 'claude': 'Claude'}


def mode(platform: str, stored: str | None) -> str:
    default, alternative = MODES[platform]
    return alternative if stored == alternative else default


def section(data: config.Config, path: str) -> tuple[config.Document, str]:
    parts = path.split('.')
    if not config._document(data):
        raise config.ConfigError('Invalid settings')
    node: config.Document = data
    for part in parts[:-1]:
        child = node[part]
        if not isinstance(child, dict):
            raise config.ConfigError('Unknown section')
        node = child
    return node, parts[-1]


def edit(current: config.Config, fields: Mapping[str, str | bool]) -> config.Config:
    draft = deepcopy(current)
    for path, value in fields.items():
        group, key = section(draft, path)
        try:
            if isinstance(value, bool):
                group[key] = value
            elif key.endswith('_percent'):
                group[key] = float(value)
            elif type(group[key]) is int:
                group[key] = int(value)
            elif key == 'order':
                group[key] = [item for item in value.split(',')]
            else:
                group[key] = value or None
        except ValueError:
            raise config.ConfigError(f'Invalid number: {path}') from None
    return config.validate_config(draft)


def probe(services: portable.Services, draft: config.Config, provider: str, pending: str = '') -> None:
    """One poll only; bypass scheduler acceptance, history and alerts."""
    def key(source: str) -> str:
        if source == 'keyring' and pending:
            return credentials._validated(pending)
        return services.key(source)

    if provider == 'openrouter':
        OpenRouterProvider(key).poll(draft['providers']['openrouter'])
    elif provider == 'codex':
        CodexProvider().poll(draft['providers']['codex'])
    else:
        raise config.ConfigError('Unsupported connection test')
