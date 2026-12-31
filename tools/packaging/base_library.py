"""Observed base_library.zip directory only; no content, origin or license claims."""

from dataclasses import dataclass
import hashlib
import keyword
import os
from pathlib import Path
import re
import stat
import struct
from typing import Final, Literal


_MAX_BYTES: Final = 8 * 1024 * 1024
_MAX_DIRECTORY: Final = 256 * 1024
_MAX_ENTRIES: Final = 2048
_END: Final = struct.Struct('<4s4H2IH')
_CENTRAL: Final = struct.Struct('<4s6H3I5H2I')


@dataclass(frozen=True, slots=True)
class Entry:
    name: str
    kind: Literal['module', 'package']


@dataclass(frozen=True, slots=True)
class BaseLibrary:
    size: int
    sha256: str
    module_count: int
    package_count: int
    entries: tuple[Entry, ...]


class InvalidBaseLibrary(ValueError):
    def __str__(self) -> str:
        return 'Invalid or unavailable base library'


def _regular(info: os.stat_result) -> tuple[int, ...]:
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_ino:
        raise InvalidBaseLibrary
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_mode


def _lstat(path: Path) -> os.stat_result:
    info = path.lstat()
    if getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise InvalidBaseLibrary
    return info


def _snapshot(path: Path) -> tuple[int, ...]:
    if not path.is_absolute() or '..' in path.parts or path.name != 'base_library.zip':
        raise InvalidBaseLibrary
    if os.name == 'nt' and (len(path.drive) != 2 or any(':' in p for p in path.parts[1:])):
        raise InvalidBaseLibrary
    for parent in reversed(path.parents):
        if not stat.S_ISDIR(_lstat(parent).st_mode):
            raise InvalidBaseLibrary
    return _regular(_lstat(path))


def _opener(name: str, flags: int) -> int:
    return os.open(name, flags | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))


def _read(path: Path, size: int) -> bytes:
    before = _snapshot(path)
    if before[2] != size:
        raise InvalidBaseLibrary
    with open(path, 'rb', opener=_opener) as source:
        if _regular(os.fstat(source.fileno())) != before:
            raise InvalidBaseLibrary
        data = source.read(size + 1)
        if len(data) != size or _regular(os.fstat(source.fileno())) != before:
            raise InvalidBaseLibrary
        if _snapshot(path) != before:
            raise InvalidBaseLibrary
    return data


def _entry(raw: bytes) -> Entry:
    # Work from raw bytes: ZIP readers may truncate NULs or normalize separators.
    if not raw.endswith(b'.pyc'):
        raise InvalidBaseLibrary
    parts = raw[:-4].decode('ascii').split('/')
    package = parts[-1] == '__init__'
    if package:
        parts.pop()
    name = '.'.join(parts)
    if not 1 <= len(name) <= 255:
        raise InvalidBaseLibrary
    for part in parts:
        if not part.isidentifier() or keyword.iskeyword(part) or part.lower() == '__init__':
            raise InvalidBaseLibrary
    return Entry(name, 'package' if package else 'module')


def _directory(data: bytes) -> tuple[Entry, ...]:
    """Accept only contiguous, stored ZIP32 records in writer order, without extensions."""
    end = len(data) - _END.size
    signature, disk, start_disk, here, count, length, start, comment = _END.unpack_from(data, end)
    if (signature != b'PK\x05\x06' or disk or start_disk or comment or here != count
            or not 1 <= count <= _MAX_ENTRIES or length > _MAX_DIRECTORY
            or start + length != end):
        raise InvalidBaseLibrary

    cursor = start
    local = 0
    entries: list[Entry] = []
    for _ in range(count):
        if cursor + _CENTRAL.size > end:
            raise InvalidBaseLibrary
        (magic, creator, needed, flags, method, _, _, _, packed, size, width, extra,
         note, volume, internal, attributes, offset) = _CENTRAL.unpack_from(data, cursor)
        if (magic != b'PK\x01\x02' or creator >> 8 not in (0, 3) or needed not in (10, 20)
                or flags or method or not size or packed != size or extra or note or volume
                or internal or attributes & 0xffff or offset != local
                or stat.S_IFMT(attributes >> 16) not in (0, stat.S_IFREG)):
            raise InvalidBaseLibrary
        name_start = cursor + _CENTRAL.size
        if width > 268 or name_start + width > end:
            raise InvalidBaseLibrary
        raw = data[name_start:name_start + width]
        # Version through extra length are identical in both headers. Skip payload by size.
        header = b'PK\x03\x04' + data[cursor + 6:cursor + 32] + raw
        if local + len(header) + size > start or not data.startswith(header, local):
            raise InvalidBaseLibrary
        local += len(header) + size
        cursor = name_start + width
        entries.append(_entry(raw))
    if cursor != end or local != start:
        raise InvalidBaseLibrary

    # Sorting by components makes each namespace contiguous, with its parent first.
    ordered = sorted(entries, key=lambda e: e.name.lower().split('.'))
    for left, right in zip(ordered, ordered[1:]):
        a, b = left.name.split('.'), right.name.split('.')
        for x, y in zip(a, b):
            if x.lower() != y.lower():
                break
            if x != y:
                raise InvalidBaseLibrary
        else:
            if len(a) == len(b) or left.kind == 'module':
                raise InvalidBaseLibrary
    return tuple(sorted(entries, key=lambda entry: entry.name))


def inspect_base_library(path: Path, *, expected_size: int, expected_sha256: str) -> BaseLibrary:
    """Inspect an absolute path under a caller-controlled, quiescent build root.

    Require the raw archive's size and lowercase SHA-256. Never open members or
    verify their CRCs. Raise InvalidBaseLibrary without disclosing paths.
    """
    if (not isinstance(path, Path) or type(expected_size) is not int
            or not _END.size <= expected_size <= _MAX_BYTES or type(expected_sha256) is not str
            or not re.fullmatch('[0-9a-f]{64}', expected_sha256)):
        raise InvalidBaseLibrary
    try:
        data = _read(path, expected_size)
        digest = hashlib.sha256(data).hexdigest()
        if digest != expected_sha256:
            raise InvalidBaseLibrary
        entries = _directory(data)
    except (OSError, ValueError, struct.error):
        raise InvalidBaseLibrary from None
    packages = sum(entry.kind == 'package' for entry in entries)
    return BaseLibrary(len(data), digest, len(entries) - packages, packages, entries)
