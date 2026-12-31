"""CI-only ZIP directory evidence for a fresh, quiescent desktop build."""

import hashlib
import json
import os
import stat
import tempfile
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Final

from tools.packaging import inventory, package_evidence
from tools.packaging.base_library import inspect_base_library
from tools.packaging.preflight import PreflightError, artifact_name

REPORT: Final = 'base-library-evidence.json'
FLAG: Final = 'DESKTOP_BASE_LIBRARY_EVIDENCE'


def _key(name: str) -> str:
    return unicodedata.normalize('NFD', name.casefold())


def _inventory_path(build: Path, report: str = REPORT) -> Path:
    source = Path(os.getenv('DESKTOP_INVENTORY', ''))
    if (not source.is_absolute() or source.name != 'inventory.json' or '..' in source.parts
            or source.parent.resolve(strict=True) != source.parent):
        raise PreflightError('Expected canonical external inventory.json')
    build_info = build.lstat()
    for parent in source.parents:
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or os.path.samestat(info, build_info)
                or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise PreflightError('Unsafe inventory directory')
    names = [item.name for item in source.parent.iterdir()]
    if [name for name in names if _key(name) == source.name] != [source.name]:
        raise PreflightError('Expected exactly one inventory')
    if any(_key(name) == report for name in names):
        raise PreflightError('Desktop evidence already exists')
    return source


def _pins(entries: list[inventory.Entry], relative: str) -> tuple[int, str]:
    seen: set[str] = set()
    pins = None
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get('path'), str):
            raise PreflightError('Invalid inventory entry')
        name = entry['path']
        path = PurePosixPath(name)
        key = _key(name)
        if (not path.parts or path.is_absolute() or '..' in path.parts or str(path) != name
                or ':' in name or '\\' in name or not name.isprintable() or key in seen):
            raise PreflightError('Unsafe or ambiguous inventory path')
        seen.add(key)
        # A Frameworks link on macOS is not the original Resources file.
        if _key(path.name) != 'base_library.zip':
            continue
        if 'target' in entry:
            if (name == relative or 'size' in entry or 'sha256' in entry
                    or not isinstance(entry['target'], str) or not entry['target']):
                raise PreflightError('Ambiguous base library link')
            continue
        size, digest = entry.get('size'), entry.get('sha256')
        if name != relative or type(size) is not int or not isinstance(digest, str):
            raise PreflightError('Unexpected base library file')
        pins = size, digest
    if pins is None:
        raise PreflightError('Missing base library file')
    return pins


def record(app: Path, target: str, tag: str) -> None:
    """Run immediately after capture on the original build/freeze/dist product."""
    if os.getenv(FLAG) != '1':
        return
    try:
        if app.parent.parts[-2:] != ('freeze', 'dist') or not app.is_absolute():
            raise PreflightError('Expected original freeze output')
        source = _inventory_path(app.parents[2])
        before = package_evidence._input(source)
        if before.st_size > 16 * 1024 * 1024:
            raise PreflightError('Oversized inventory')
        with source.open('rb') as stream:
            if not os.path.samestat(before, os.fstat(stream.fileno())):
                raise PreflightError('Inventory replaced')
            raw = stream.read(before.st_size + 1)
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=package_evidence._unique)
        identity = {'target': target, 'tag': tag, 'revision': inventory.revision(),
                    'intended_artifact': artifact_name(target, tag)}
        if (not isinstance(data, dict) or type(data.get('schema')) is not int or data['schema'] != 1
                or any(data.get(k) != v for k, v in identity.items()) or not isinstance(data.get('entries'), list)):
            raise PreflightError('Inventory does not match this build')
        relative = ('Contents/Resources/base_library.zip' if target.startswith('macos-')
                    else '_internal/base_library.zip')
        size, digest = _pins(data['entries'], relative)
        library = inspect_base_library(app / relative, expected_size=size, expected_sha256=digest)
        report = {
            'schema': 1, **identity, 'inventory_sha256': hashlib.sha256(raw).hexdigest(),
            'archive': {'path': relative, 'size': library.size, 'sha256': library.sha256},
            'module_count': library.module_count, 'package_count': library.package_count,
            'entries': [{'name': entry.name, 'kind': entry.kind} for entry in library.entries],
        }
        with tempfile.TemporaryDirectory(dir=source.parent) as tmp:
            staged = Path(tmp) / REPORT
            staged.write_bytes((json.dumps(report, sort_keys=True, indent=2) + '\n').encode())
            after = package_evidence._input(source)
            if (not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns
                    or before.st_size != len(raw) or after.st_size != len(raw)):
                raise PreflightError('Inventory changed')
            os.link(staged, source.with_name(REPORT))
    except (OSError, ValueError, RecursionError):
        raise PreflightError('Base library evidence validation failed') from None
