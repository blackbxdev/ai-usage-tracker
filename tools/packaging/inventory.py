import base64
import hashlib
import json
import os
import platform
import re
import stat
import subprocess
import sys
import tempfile
from collections import defaultdict
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import NotRequired, TypedDict

from tools.packaging import freeze
from tools.packaging.preflight import PIN, PreflightError, artifact_name


class Entry(TypedDict):
    path: str
    roles: list[str]
    target: NotRequired[str]
    size: NotRequired[int]
    sha256: NotRequired[str]
    match: NotRequired[str]
    candidates: NotRequired[list[str]]


def revision() -> str:
    sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=freeze.ROOT, text=True).strip()
    if not re.fullmatch('[0-9a-f]{40}', sha):
        raise PreflightError('Invalid inventory revision')
    return sha


def roles(path: PurePosixPath) -> list[str]:
    result = []
    if re.search('license|licence|notice|copying|copyright', path.name, re.I):
        result.append('notice')
    if 'plugins' in path.parts and 'PySide6' in path.parts:
        result.append('qt-plugin')
    if re.fullmatch(r'Qt(?:6)?[A-Z]\w*(?:\..*)?', path.name):
        result.append('qt-module')
    if path.suffix.lower() in ('.zip', '.pkg', '.pyz'):
        result.append('opaque-archive')
    if str(path) in (freeze.NAME + '.exe', 'Contents/MacOS/' + freeze.NAME):
        result.append('bootloader-and-embedded-archive')
    return result


def validate_links(links: dict[PurePosixPath, str], directories: set[PurePosixPath],
                   files: set[PurePosixPath]) -> None:
    """Resolve against the scanned names only; never stat through a bundle link."""
    for link in links:
        current = link.parent
        pending = [link.name]
        hops = 0
        while pending:
            if current not in directories:
                raise PreflightError('Broken bundle link')
            part = pending.pop()
            if part == '..':
                if not current.parts:
                    raise PreflightError('Bundle link escapes app')
                current = current.parent
                continue
            child = current / part
            if child in links:
                hops += 1
                target = links[child]
                if (hops > 32 or target.startswith('/') or not target.isprintable()
                        or ':' in target or '\\' in target):
                    raise PreflightError('Unsafe bundle link')
                pending.extend(reversed(target.split('/')))
            else:
                current = child
        if current in link.parents or (current not in directories and current not in files):
            raise PreflightError('Recursive or missing bundle link target')


def scan(root: Path, *, mac: bool) -> list[Entry]:
    entries: list[Entry] = []
    links: dict[PurePosixPath, str] = {}
    directories: set[PurePosixPath] = set()
    files: set[PurePosixPath] = set()
    pending = [root]
    snapshots = {}
    while pending:
        path = pending.pop()
        info = path.lstat()
        snapshots[path] = info
        rel = PurePosixPath(path.relative_to(root).as_posix())
        name = str(rel)
        if (not name.isprintable() or ':' in name or '\\' in name
                or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or (path == root and not stat.S_ISDIR(info.st_mode))):
            raise PreflightError('Unsafe inventory path')
        if stat.S_ISDIR(info.st_mode):
            directories.add(rel)
            pending.extend(path.iterdir())
            continue
        entry: Entry = {'path': name, 'roles': roles(rel)}
        if mac and stat.S_ISLNK(info.st_mode):
            links[rel] = os.readlink(path)
            entry['target'] = links[rel]
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            with path.open('rb') as stream:
                if not os.path.samestat(info, os.fstat(stream.fileno())):
                    raise PreflightError('Payload replaced')
                entry['sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
                if stream.tell() != info.st_size:
                    raise PreflightError('Incomplete payload read')
            entry['size'] = info.st_size
            files.add(rel)
        else:
            raise PreflightError('Unsupported payload entry')
        entries.append(entry)
    if not files:
        raise PreflightError('Empty payload')
    validate_links(links, directories, files)
    for path, before in snapshots.items():
        after = path.lstat()
        if (not os.path.samestat(before, after) or before.st_size != after.st_size
                or before.st_mode != after.st_mode or before.st_nlink != after.st_nlink
                or before.st_mtime_ns != after.st_mtime_ns or before.st_ctime_ns != after.st_ctime_ns):
            raise PreflightError('Payload changed during scan')
    return sorted(entries, key=lambda entry: entry['path'])


def provenance(entries: list[Entry]) -> dict[str, str]:
    versions = {}
    records: defaultdict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for source in (freeze.TOOLS / 'requirements-freeze.txt', freeze.ROOT / 'tools/ci/desktop.txt'):
        for line in source.read_text(encoding='utf-8').splitlines():
            pin = PIN.fullmatch(line.strip())
            if not pin or pin['platform'] not in (None, sys.platform):
                continue
            package = pin['package']
            dist = metadata.distribution(package)
            versions[package] = dist.version
            for item in dist.files or ():
                if item.is_absolute() or '..' in item.parts or ':' in str(item) or '\\' in str(item):
                    continue
                digest = item.hash.value if item.hash and item.hash.mode == 'sha256' else ''
                records[item.name].append((package, str(item), digest))
    for entry in entries:
        if 'sha256' not in entry:
            continue
        path = entry['path']
        digest = base64.urlsafe_b64encode(bytes.fromhex(entry['sha256'])).decode().rstrip('=')
        verified, inferred = [], []
        for package, record, expected in records[PurePosixPath(path).name]:
            if expected == digest:
                verified.append(f'{package}:{record}')
            elif path.endswith('/' + record):
                inferred.append(f'{package}:{record}')
        entry['match'] = 'verified-record-sha256' if verified else 'inferred-path' if inferred else 'unresolved'
        entry['candidates'] = sorted(verified or inferred)
    return versions


def capture(app: Path, target: str, tag: str) -> None:
    destination = os.getenv('DESKTOP_INVENTORY')
    if destination is None:
        return
    output = Path(destination)
    parent = output.parent.resolve(strict=True)
    if (output.suffix != '.json' or ':' in output.name or parent.is_relative_to(app.resolve(strict=True))
            or any(app.samefile(directory) for directory in (parent, *parent.parents))):
        raise PreflightError('Expected external JSON path')
    entries = scan(app, mac=target.startswith('macos-'))
    content = render(entries, target, tag)
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        staged = Path(tmp) / 'inventory.json'
        staged.write_bytes(content)
        os.link(staged, parent / output.name)


def render(entries: list[Entry], target: str, tag: str) -> bytes:
    """Produce canonical evidence from a fresh scan in the same build environment."""
    artifact = artifact_name(target, tag)
    inputs = provenance(entries)
    report = {
        'schema': 1, 'target': target, 'tag': tag, 'revision': revision(), 'intended_artifact': artifact,
        'scope': 'Normal frozen app before packaging; roles inferred from names. Inputs are not proof of shipment.',
        'unreviewed': ['archive contents', 'bootloader origin', 'installer, uninstaller and helpers',
                       'installed or copied result', 'linked dependencies', 'license compliance'],
        'implementation': platform.python_implementation(),
        'python': platform.python_version(), 'python_build': platform.python_build(),
        'python_compiler': platform.python_compiler(), 'build_inputs': inputs, 'entries': entries,
    }
    return (json.dumps(report, sort_keys=True, indent=2) + '\n').encode()
