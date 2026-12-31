"""Offline desktop notice selection and SHA-256 checks (LF bytes)."""

import hashlib
import stat
from pathlib import Path
from typing import Final

DIRECTORY: Final = Path('licenses/desktop')
SHARED: Final = {
    'INDEX.txt': '4235a6128f69114d1ead2baccd961b7fe7fbac109e5f84e2629f5d1f0d2bf2dc',
    'Apache-2.0.txt': 'c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4',
    'GPL-3.0-only.txt': '8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903',
    'LGPL-3.0-only.txt': 'da7eabb7bafdf7d3ae5e9f223aa5bdc1eece45ac569dc21b3b037520b4464768',
    'PyInstaller.txt': '571f650c741ae1f6d8b689ef639b02c93297b84cef32db7c5211674d7b6fc094',
    'Python.txt': '3b2f81fe21d181c499c59a256c8e1968455d6689d269aa85373bfb6af41da3bf',
    'tzdata.txt': '33e8e5002d3512d3fcc2282b995e6bad9d334781b9c5ac31843f404900e1f3b4',
}
WINDOWS: Final = {
    'pywin32.txt': 'fa810629bba5fecc9ffc3acb3e9961dfd86bdc6f9aff4a7c3bbecadc94584a28',
    'llvmpipe.txt': 'f1ca363c3a244f80d0eeaf6ea620f02366f974303b422ab9acbfe7e1e117ee4e',
}
MAC: Final = dict.fromkeys((
    'pyobjc-core.txt', 'pyobjc-framework-Cocoa.txt', 'pyobjc-framework-Security.txt',
    'pyobjc-framework-UserNotifications.txt'), '0ca04b07928d4872b9d9bb22187ca0426dd8bfab08f26eada0999a71dc81aaff')


def files(mac: bool) -> tuple[Path, ...]:
    return tuple(DIRECTORY / name for name in (*SHARED, *(MAC if mac else WINDOWS)))


def problem(root: Path, mac: bool, *, frozen: bool = False) -> str | None:
    """Check real directories from the checkout or product root, never following redirects."""
    data = root / ('Contents/Resources' if mac else '_internal') if frozen else root
    directory = data / DIRECTORY
    expected = SHARED | (MAC if mac else WINDOWS)
    path = root
    try:
        for part in ('', *directory.relative_to(root).parts):
            path = path / part
            if path.is_junction() or not stat.S_ISDIR(path.lstat().st_mode):
                return f'Invalid notice directory: {path}'
        for name, digest in expected.items():
            path = directory / name
            if not stat.S_ISREG(path.lstat().st_mode):
                return f'Invalid notice file: {path}'
            content = path.read_bytes().replace(b'\r\n', b'\n')
            if hashlib.sha256(content).hexdigest() != digest:
                return f'Incorrect notice: {path}'
        if frozen:
            extra = {entry.name for entry in directory.iterdir()} - expected.keys()
            if extra:
                return f'Unexpected notices in {directory}: {sorted(extra)}'
    except OSError as exc:
        return f'Cannot check desktop notices: {exc}'
    return None
