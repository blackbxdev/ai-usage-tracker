"""Bind normal desktop constructor inputs to a quiescent PR build's inventory."""

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from typing import Final

from tools.packaging import base_library_evidence, freeze, freezer_inputs, inventory, package_evidence
from tools.packaging.preflight import PreflightError

FLAG: Final = 'DESKTOP_FREEZER_INPUT_EVIDENCE'
REPORT: Final = 'freezer-input-evidence.json'


def build(target: str, tag: str, output: Path) -> Path:
    if os.getenv(FLAG) == '1':
        return freeze.build(target, tag, output, freezer_inputs=True)
    return freeze.build(target, tag, output)


def _read(path: Path, limit: int) -> tuple[bytes, os.stat_result]:
    before = package_evidence._input(path)
    if before.st_size > limit:
        raise PreflightError('Oversized evidence input')
    with path.open('rb') as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise PreflightError('Evidence input replaced')
        raw = stream.read(before.st_size + 1)
    if len(raw) != before.st_size:
        raise PreflightError('Incomplete evidence input')
    return raw, before


def _rows(entries: list[freezer_inputs.Entry]) -> freezer_inputs.Inputs:
    # Re-run the producer's validation and serialization. Sources were deliberately discarded.
    if not isinstance(entries, list) or len(entries) > 10000:
        raise PreflightError('Invalid input list')
    return [(entry['name'], '-', entry['kind']) for entry in entries]


def _inventory(raw: bytes, target: str, tag: str) -> str:
    """Rebuild canonical metadata from file pins, without reopening payload files."""
    data = json.loads(raw.decode(), object_pairs_hook=package_evidence._unique)
    if not isinstance(data, dict) or not isinstance(data.get('entries'), list):
        raise PreflightError('Invalid inventory')
    entries: list[inventory.Entry] = []
    files: set[PurePosixPath] = set()
    directories: set[PurePosixPath] = set()
    links: dict[PurePosixPath, str] = {}
    seen: set[str] = set()
    for item in data['entries']:
        name = item['path']
        if not isinstance(name, str) or len(name) > 4096 or name.count('/') > 128:
            raise PreflightError('Invalid inventory name')
        path = PurePosixPath(name)
        key = base_library_evidence._key(name)
        if (not path.parts or path.is_absolute() or '..' in path.parts or str(path) != name
                or ':' in name or '\\' in name or not name.isprintable() or key in seen):
            raise PreflightError('Unsafe inventory path')
        seen.add(key)
        directories.update(path.parents)
        entry: inventory.Entry = {'path': name, 'roles': inventory.roles(path)}
        if 'target' in item:
            link = item['target']
            if not target.startswith('macos-') or not isinstance(link, str) or not 1 <= len(link) <= 4096:
                raise PreflightError('Invalid inventory link')
            links[path] = link
            entry['target'] = link
        else:
            size, digest = item['size'], item['sha256']
            if type(size) is not int or size < 0 or not re.fullmatch('[0-9a-f]{64}', digest):
                raise PreflightError('Invalid inventory file')
            files.add(path)
            entry['size'], entry['sha256'] = size, digest
        entries.append(entry)
    if not files or any(base_library_evidence._key(str(d)) in seen for d in directories):
        raise PreflightError('Empty or conflicting inventory')
    inventory.validate_links(links, directories, files)
    entries.sort(key=lambda entry: entry['path'])
    if inventory.render(entries, target, tag) != raw:
        raise PreflightError('Inventory does not match this checkout')
    return data['revision']


def record(app: Path, target: str, tag: str) -> None:
    """Publish only after freeze and capture, before packaging removes the workspace."""
    if os.getenv(FLAG) != '1':
        return
    try:
        run, attempt = os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT']
        if not all(re.fullmatch('[1-9][0-9]{0,19}', value) for value in (run, attempt)):
            raise PreflightError('Invalid build run')
        product = freeze.NAME + ('.app' if target.startswith('macos-') else '')
        if not app.is_absolute() or '..' in app.parts or app.parts[-3:] != ('freeze', 'dist', product):
            raise PreflightError('Unexpected desktop output')
        work = app.parents[1] / 'work/desktop'
        for directory in (*reversed(app.parents), app, work.parent, work):
            info = directory.lstat()
            if (not stat.S_ISDIR(info.st_mode)
                    or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise PreflightError('Unsafe build directory')
        source = base_library_evidence._inventory_path(app.parents[2], REPORT)
        inputs = work / freezer_inputs.REPORT
        if [p.name for p in work.iterdir() if base_library_evidence._key(p.name) == inputs.name] != [inputs.name]:
            raise PreflightError('Expected exactly one input report')
        raw, original = _read(source, 16 * 1024 * 1024)
        captured, before = _read(inputs, 4 * 1024 * 1024)
        data = json.loads(captured.decode('ascii'), object_pairs_hook=package_evidence._unique)
        expected = freezer_inputs.Build(target, tag).encode(_rows(data['pyz']), _rows(data['scripts']))
        if expected != captured:
            raise PreflightError('Unexpected desktop inputs')
        revision = _inventory(raw, target, tag)
        report = {
            'schema': 1, 'target': target, 'tag': tag, 'revision': revision,
            'intended_artifact': data['artifact'], 'run_id': run, 'run_attempt': attempt,
            'inventory_sha256': hashlib.sha256(raw).hexdigest(),
            'freezer_inputs_sha256': hashlib.sha256(captured).hexdigest(),
            'python': data['python'], 'pyinstaller': data['pyinstaller'], 'counts': data['counts'],
            'pyz': data['pyz'], 'scripts': data['scripts'],
        }
        with tempfile.TemporaryDirectory(dir=source.parent) as tmp:
            staged = Path(tmp) / REPORT
            staged.write_bytes((json.dumps(report, sort_keys=True, indent=2) + '\n').encode())
            for path, snapshot in ((source, original), (inputs, before)):
                after = package_evidence._input(path)
                if (not os.path.samestat(snapshot, after) or snapshot.st_size != after.st_size
                        or snapshot.st_mtime_ns != after.st_mtime_ns):
                    raise PreflightError('Evidence input changed')
            os.link(staged, source.with_name(REPORT))
    except (OSError, ValueError, TypeError, KeyError, ImportError, RecursionError, subprocess.SubprocessError):
        raise PreflightError('Freezer input evidence validation failed') from None
