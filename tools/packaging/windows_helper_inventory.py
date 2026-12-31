"""Observe the onefile transaction helper, not the desktop or either NSIS carrier."""

import hashlib
import importlib.metadata
import json
import os
import platform
import re
import struct
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final, TypedDict

from tools.packaging import base_library_evidence, inventory, package_evidence
from tools.packaging.preflight import PreflightError, artifact_name

REPORT: Final = 'windows-helper-inventory.json'
TARGET: Final = 'windows-x64'
PIN: Final = '6.19.0'
# PyInstaller/archive/writers.py CArchiveWriter, unsigned Windows overlay only.
COOKIE: Final = struct.Struct('!8sIIII64s')
HEADER: Final = struct.Struct('!IIIIBc')
DLL: Final = f'python{sys.version_info.major}{sys.version_info.minor}.dll'
ROLES: Final = {'b': 'native', 'x': 'data', 'm': 'module', 'M': 'package', 's': 'script',
                'z': 'archive', 'Z': 'archive', 'o': 'option'}


class Member(TypedDict):
    name: str
    type: str
    role: str
    stored_size: int
    size: int
    compressed: bool


def _role(name: str, code: str) -> str:
    if code not in ROLES:
        raise PreflightError('Unsupported helper member type')
    if code == 'o':
        if name != 'pyi-contents-directory _internal':
            raise PreflightError('Unexpected helper option')
        return 'option'
    for part in name.split('/'):
        if (not re.fullmatch(r'[A-Za-z0-9_+-][A-Za-z0-9_.+-]*', part) or part.endswith('.')
                or re.fullmatch(r'con|aux|nul|prn|com[1-9]|lpt[1-9]', part.split('.')[0].lower())):
            raise PreflightError('Unsafe helper member name')
    if code == 'b' and name.lower() == DLL:
        return 'interpreter'
    if code == 's' and name.startswith('pyi_rth_'):
        return 'runtime-hook'
    if code in ('b', 'x') and name.lower().endswith(('.zip', '.pyz')):
        return 'archive'
    return ROLES[code]


def _members(image: bytes) -> tuple[int, list[Member]]:
    """Parse only framing and contiguous TOC records. Never open member contents."""
    if len(image) < COOKIE.size or not image.startswith(b'MZ'):
        raise PreflightError('Invalid helper header')
    magic, length, offset, size, version, library = COOKIE.unpack(image[-COOKIE.size:])
    prefix = len(image) - length
    if (magic != b'MEI\x0c\x0b\x0a\x0b\x0e' or prefix < 2 or offset + size + COOKIE.size != length
            or not 0 < size <= 256 * 1024 or version != sys.version_info.major * 100 + sys.version_info.minor
            or library.lower() != DLL.encode().ljust(64, b'\0')):
        raise PreflightError('Unsupported helper cookie')
    toc = image[prefix + offset:-COOKIE.size]
    members: list[Member] = []
    seen: dict[str, str] = {}
    cursor = position = 0
    while cursor < size:
        if len(members) >= 1024 or size - cursor < HEADER.size:
            raise PreflightError('Invalid helper table')
        width, start, stored, original, flag, kind = HEADER.unpack_from(toc, cursor)
        if (not HEADER.size < width <= min(288, size - cursor) or width % 16
                or start != position or start + stored > offset or flag not in (0, 1)
                or (not flag and stored != original) or (kind == b'o' and (stored or original or flag))
                or (kind != b'o' and not stored) or original > 128 * 1024 * 1024):
            raise PreflightError('Invalid helper member bounds')
        raw, terminator, padding = toc[cursor + HEADER.size:cursor + width].partition(b'\0')
        if not terminator or len(padding) >= 16 or any(padding) or len(raw) > 240:
            raise PreflightError('Invalid helper name framing')
        name = raw.decode('ascii').replace('\\', '/')
        code = kind.decode('ascii')
        if name.lower() in seen:
            raise PreflightError('Duplicate helper member')
        seen[name.lower()] = code
        members.append(Member(name=name, type=code, role=_role(name, code), stored_size=stored,
                              size=original, compressed=bool(flag)))
        cursor += width
        position += stored
    required = {DLL: 'b', 'nsis_apply': 's', 'pyz.pyz': 'z'}
    if (position != offset or not required.items() <= seen.items()
            or seen.get('base_library.zip') not in ('b', 'x')):
        raise PreflightError('Incomplete onefile helper')
    return prefix, members


def _read(path: Path, limit: int) -> tuple[os.stat_result, bytes]:
    before = package_evidence._input(path)
    if before.st_size > limit or not before.st_ino:
        raise PreflightError('Unsupported evidence input')
    with path.open('rb') as stream:
        opened = os.fstat(stream.fileno())
        raw = stream.read(before.st_size + 1)
        for info in (opened, os.fstat(stream.fileno()), package_evidence._input(path)):
            if (not os.path.samestat(before, info) or info.st_size != len(raw) or before.st_size != len(raw)
                    or info.st_mtime_ns != before.st_mtime_ns):
                raise PreflightError('Unstable evidence input')
    return before, raw


def _run_number(key: str) -> str:
    value = os.getenv(key, '')
    if not re.fullmatch('[1-9][0-9]{0,19}', value):
        raise PreflightError('Invalid run identity')
    return value


@contextmanager
def observe(directory: Path, tag: str) -> Iterator[None]:
    """Bracket makensis and publish create-only evidence only on successful return."""
    if os.getenv('WINDOWS_HELPER_INVENTORY') != '1':
        yield
        return
    try:
        if (directory.name != 'compiler' or directory.resolve(strict=True) != directory.absolute()
                or importlib.metadata.version('PyInstaller') != PIN):
            raise PreflightError('Unexpected helper build')
        source = base_library_evidence._inventory_path(directory.parent, REPORT)
        original, raw = _read(source, 16 * 1024 * 1024)
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=package_evidence._unique)
        identity = {'target': TARGET, 'tag': tag, 'revision': inventory.revision(),
                    'intended_artifact': artifact_name(TARGET, tag)}
        if (not isinstance(data, dict) or type(data.get('schema')) is not int or data['schema'] != 1
                or any(data.get(k) != v for k, v in identity.items())
                or not isinstance(data.get('entries'), list) or not data['entries']):
            raise PreflightError('Mismatched desktop inventory')
        helper = directory / 'nsis_apply.exe'
        before, image = _read(helper, 64 * 1024 * 1024)
        prefix, members = _members(image)
        report = {
            'schema': 1, **identity, 'run_id': _run_number('GITHUB_RUN_ID'),
            'run_attempt': _run_number('GITHUB_RUN_ATTEMPT'), 'python': platform.python_version(),
            'pyinstaller': PIN, 'inventory_sha256': hashlib.sha256(raw).hexdigest(),
            'filename': helper.name, 'size': len(image), 'sha256': hashlib.sha256(image).hexdigest(),
            'scope': 'makensis input; outer CArchive metadata only. Roles inferred from names and types.',
            'unverified': ['nested archive contents', 'bootloader origin and modifications',
                           'installer inclusion', 'uninstaller inclusion'],
            'opaque_executable_prefix': {'size': prefix, 'sha256': hashlib.sha256(image[:prefix]).hexdigest()},
            'members': members,
        }
        content = (json.dumps(report, sort_keys=True, indent=2) + '\n').encode()
        if len(content) > 512 * 1024:
            raise PreflightError('Oversized report')
    except (OSError, ValueError, RecursionError, importlib.metadata.PackageNotFoundError):
        raise PreflightError('Helper inventory validation failed') from None

    yield

    try:
        if base_library_evidence._inventory_path(directory.parent, REPORT) != source:
            raise PreflightError('Changed report destination')
        for path, initial, digest in ((helper, before, report['sha256']), (source, original, report['inventory_sha256'])):
            after, current = _read(path, initial.st_size)
            if (not os.path.samestat(initial, after) or initial.st_mtime_ns != after.st_mtime_ns
                    or hashlib.sha256(current).hexdigest() != digest):
                raise PreflightError('Changed evidence input')
        with tempfile.TemporaryDirectory(dir=source.parent) as tmp:
            staged = Path(tmp) / REPORT
            staged.write_bytes(content)
            os.link(staged, source.with_name(REPORT))
    except (OSError, ValueError):
        raise PreflightError('Helper inventory publication failed') from None
