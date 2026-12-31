"""Bind a checked desktop installer to the exact frozen inventory uploaded by CI."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from typing import TypeVar

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ai_usage_tracker.version import VERSION
from tools.packaging import inventory
from tools.packaging.preflight import TARGETS, PreflightError, artifact_name


T = TypeVar('T')


def _unique(pairs: list[tuple[str, T]]) -> dict[str, T]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise PreflightError('Duplicate inventory key')
    return fields


def _input(path: Path) -> os.stat_result:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise PreflightError('Expected a nonempty, unlinked regular file')
    return info


def record(target: str, build: Path, reports: Path) -> None:
    """Write a separate, create-only report after native delivered-tree verification."""
    tag = 'v' + VERSION
    filename = artifact_name(target, tag)
    for directory in (build, reports):
        if directory.resolve(strict=True) != directory or not directory.is_dir():
            raise PreflightError('Expected canonical absolute directories')
    candidates = [p.name for p in build.iterdir() if p.suffix.casefold() in ('.exe', '.dmg')]
    if candidates != [filename]:
        raise PreflightError('Expected exactly the final installer')
    names = [p.name for p in reports.iterdir()]
    if [n for n in names if n.casefold() == 'inventory.json'] != ['inventory.json']:
        raise PreflightError('Expected exactly one inventory')
    if any(n.casefold() == 'package-evidence.json' for n in names):
        raise FileExistsError('Package evidence already exists')

    source = reports / 'inventory.json'
    original = _input(source)
    raw = source.read_bytes()
    data = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    revision = inventory.revision()
    expected = {'target': target, 'tag': tag, 'revision': revision, 'intended_artifact': filename}
    if (not isinstance(data, dict) or type(data.get('schema')) is not int or data['schema'] != 1
            or any(data.get(key) != value for key, value in expected.items())
            or not isinstance(data.get('entries'), list) or not data['entries']):
        raise PreflightError('Inventory does not match this build')

    installer = build / filename
    before = _input(installer)
    digest = hashlib.sha256()
    size = 0
    with installer.open('rb') as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise PreflightError('Installer replaced')
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            digest.update(chunk)
    for path, info, count in ((installer, before, size), (source, original, len(raw))):
        after = _input(path)
        if (not os.path.samestat(info, after) or info.st_mtime_ns != after.st_mtime_ns
                or info.st_size != count or after.st_size != count):
            raise PreflightError('Package input changed')

    report = {
        'schema': 1, 'target': target, 'tag': tag, 'revision': revision, 'filename': filename,
        'installer_bytes': size, 'installer_sha256': digest.hexdigest(),
        'inventory_sha256': hashlib.sha256(raw).hexdigest(),
    }
    with (reports / 'package-evidence.json').open('xb') as output:
        output.write((json.dumps(report, sort_keys=True, indent=2) + '\n').encode())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', choices=tuple(TARGETS))
    parser.add_argument('build', type=Path)
    parser.add_argument('reports', type=Path)
    args = parser.parse_args()
    try:
        record(args.target, args.build, args.reports)
    except (OSError, ValueError, subprocess.SubprocessError):
        sys.exit('Package evidence validation failed')
