"""Resolve XDG locations at call time without creating anything."""

import os
from pathlib import Path


def _directory(variable: str, fallback: str) -> Path:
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
