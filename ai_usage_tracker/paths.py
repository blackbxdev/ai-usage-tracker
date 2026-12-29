"""Resolve per-user locations at call time without creating anything."""

import os
import sys
from pathlib import Path


def _directory(variable: str, fallback: str) -> Path:
    if sys.platform == 'win32':
        roaming = variable == 'XDG_CONFIG_HOME'
        root = Path(os.getenv('APPDATA' if roaming else 'LOCALAPPDATA', ''))
        if not root.is_absolute():
            root = Path.home() / 'AppData' / ('Roaming' if roaming else 'Local')
        return root / 'ai-usage-tracker' / variable.split('_')[1].lower()
    if sys.platform == 'darwin':
        library = Path.home() / 'Library'
        if variable == 'XDG_CACHE_HOME':
            return library / 'Caches' / 'ai-usage-tracker'
        return library / 'Application Support' / 'ai-usage-tracker' / variable.split('_')[1].lower()
    root = Path(os.getenv(variable, ''))
    return (root if root.is_absolute() else Path.home() / fallback) / 'ai-usage-tracker'


def config_dir() -> Path:
    return _directory('XDG_CONFIG_HOME', '.config')


def config_path() -> Path:
    return config_dir() / 'config.json'


def state_dir() -> Path:
    return _directory('XDG_STATE_HOME', '.local/state')


def cache_dir() -> Path:
    return _directory('XDG_CACHE_HOME', '.cache')
