"""Bound local input before handing still PNG data to AppKit."""

import struct
from collections.abc import Iterator
from pathlib import Path
from typing import Final

from ..paths import config_dir

ROOT: Final = Path(__file__).resolve().parents[2] / 'assets' / 'providers'
FILES: Final = {'openrouter': 'balance.png', 'codex': 'quota.png', 'claude': 'claude.png'}
LIMIT: Final = 1024 * 1024


def candidates(provider: str, selected: str | None) -> Iterator[bytes]:
    paths = [config_dir() / 'icons' / f'{provider}.png', ROOT / FILES[provider]]
    if selected:
        paths.insert(0, Path(selected))
    for path in paths:
        try:
            if not path.is_file() or path.is_symlink():
                continue
            with path.open('rb') as stream:
                data = stream.read(LIMIT + 1)
        except OSError:
            continue
        if not 33 <= len(data) <= LIMIT or b'acTL' in data:
            continue
        if not data.startswith(b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'):
            continue
        if all(0 < n <= 1024 for n in struct.unpack_from('>II', data, 16)):
            yield data
