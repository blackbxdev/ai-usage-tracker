"""Observe installed native inputs, not wheel members or processed app bytes."""

import base64
import csv
import hashlib
import io
import json
import os
import posixpath
import re
import stat
import struct
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import Final

from tools.packaging import inventory, wheel_evidence
from tools.packaging.preflight import PreflightError

REPORT: Final = 'macos-qt-inputs.json'
BUNDLE_REPORT: Final = 'macos-qt-bundle.json'
ARCH: Final = {'macos-arm64': 'arm64', 'macos-x64': 'x86_64'}
OWNERS: Final = {'PySide6': 'PySide6-Essentials', 'shiboken6': 'shiboken6'}
SELECT: Final = re.compile(r'pyside6|shiboken6|(?:^|/)(?:lib)?qt', re.I)
Row = tuple[str, str, str]


def _safe(name: str) -> str:
    if len(name) > 512 or not all(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.+-]{0,127}', part)
                                  for part in name.split('/')):
        raise PreflightError('Invalid Qt input name')
    return name


def _architectures(data: bytes) -> list[str]:
    """Read thin or universal2 headers from the very bytes hashed below."""
    cpus = {0x01000007: 'x86_64', 0x0100000C: 'arm64'}
    slices = []
    if data[:4] in (b'\xca\xfe\xba\xbe', b'\xca\xfe\xba\xbf'):
        count, = struct.unpack_from('>I', data, 4)
        entry = struct.Struct('>IIIII' if data[3] == 0xbe else '>IIQQII')
        if count not in (1, 2):
            raise PreflightError('Unexpected Mach-O slice count')
        end = 8 + entry.size * count
        for index in range(count):
            cpu, subtype, offset, size, *_ = entry.unpack_from(data, 8 + index * entry.size)
            slices.append((offset, size, cpu, subtype))
    else:
        end = 0
        slices.append((0, len(data), *struct.unpack_from('<II', data, 4)))
    names = []
    for offset, size, cpu, subtype in sorted(slices):
        if offset < end or size < 32 or offset + size > len(data):
            raise PreflightError('Invalid Mach-O bounds')
        end = offset + size
        if (struct.unpack_from('<III', data, offset) != (0xFEEDFACF, cpu, subtype)
                or cpus[cpu] in names or subtype & 0xffffff != (3 if cpus[cpu] == 'x86_64' else 0)):
            raise PreflightError('Invalid Mach-O architecture')
        names.append(cpus[cpu])
    return sorted(names)


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= 256 << 20:
        raise PreflightError('Expected a regular native input')
    # Windows CPython 3.12 reports creation time for lstat ctime but change time for fstat ctime.
    timestamp = info.st_birthtime_ns if sys.platform == 'win32' else info.st_ctime_ns
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, timestamp


def _snapshot(path: Path) -> tuple[int, ...]:
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise PreflightError('Expected canonical native input')
    return _stamp(path.lstat())


@dataclass(frozen=True, slots=True)
class Report:
    raw: bytes
    sources: tuple[tuple[Path, tuple[int, ...]], ...]

    def publish(self, dist: Path, *, bundle: bool = False) -> None:
        name = BUNDLE_REPORT if bundle else REPORT
        try:
            inventory_path = Path(os.environ['DESKTOP_INVENTORY'])
            parent = inventory_path.parent
            if (inventory_path.name != 'inventory.json' or parent.resolve(strict=True) != parent
                    or dist.resolve(strict=True) != dist or dist.parts[-2:] != ('freeze', 'dist')
                    or any(p.samefile(dist.parents[1]) or p.suffix.casefold() == '.app'
                           for p in inventory_path.parents)
                    or any(p.name.casefold() == name for p in parent.iterdir())):
                raise PreflightError('Expected fresh external evidence path')
            with tempfile.TemporaryDirectory(dir=parent) as tmp:
                staged = Path(tmp) / name
                staged.write_bytes(self.raw)
                if any(_snapshot(path) != before for path, before in self.sources):
                    raise PreflightError('Qt input changed')
                os.link(staged, parent / name)
        except (KeyError, OSError, RuntimeError, IndexError):
            raise PreflightError('Cannot publish Qt inputs') from None


@dataclass(frozen=True, slots=True)
class Record:
    owner: str
    relative: str
    digest: str
    size: str


def _records(paths: set[Path], pins: dict[str, str]) -> dict[Path, Record]:
    # The spec adds search paths; visit each installed root only once. Inspect
    # other distributions too: a second claim is ambiguous even for equal bytes.
    roots = sorted({str(Path(p).resolve()) for p in sys.path if p and Path(p).is_dir()})
    selected = {str(p).casefold(): p for p in paths}
    records: dict[Path, Record] = {}
    seen: set[str] = set()
    for dist in metadata.distributions(path=roots):
        root = Path(str(dist.locate_file('')))
        owner = re.sub('[-_.]+', '-', dist.name).lower()
        text = dist.read_text('RECORD')
        if owner in ('pyside6-essentials', 'shiboken6'):
            package = 'shiboken6' if owner == 'shiboken6' else 'PySide6-Essentials'
            if owner in seen or dist.version != pins[package] or not text:
                raise PreflightError('Missing or ambiguous Qt distribution')
            seen.add(owner)
        if not text:
            continue
        for row in csv.reader(io.StringIO(text), strict=True):
            name, digest, size = row
            candidate = root / name
            path = selected.get(os.path.abspath(candidate).casefold())
            if path is None:
                continue
            relative = _safe(path.relative_to(root).as_posix())
            expected = OWNERS[relative.split('/')[0]]
            if name != relative or path in records or owner != expected.lower():
                raise PreflightError('Conflicting Qt RECORD path')
            records[path] = Record(expected, relative, digest, size)
    if records.keys() != paths or len(selected) != len(paths):
        raise PreflightError('Incomplete Qt RECORD coverage')
    return records


def capture(target: str, tag: str, binaries: list[Row]) -> Report:
    try:
        arch = ARCH[target]
        run, attempt = os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT']
        revision = inventory.revision()
        if (not all(re.fullmatch('[1-9][0-9]{0,19}', value) for value in (run, attempt))
                or os.getenv('GITHUB_SHA', revision) != revision
                or not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+(?:-beta\.[0-9]+)?', tag)):
            raise PreflightError('Invalid Qt build identity')
        pins = wheel_evidence.pins(target)
        if metadata.version('PyInstaller') != pins['PyInstaller']:
            raise PreflightError('Unexpected freezer version')
        inputs: dict[Path, tuple[str, str]] = {}
        aliases: dict[str, str] = {}
        names: set[PurePosixPath] = set()
        destinations: Counter[PurePosixPath] = Counter()
        for dest, src, kind in binaries:
            destinations[PurePosixPath(posixpath.normpath(dest).casefold())] += 1
            source_name = str(src).replace('\\', '/').rsplit('/site-packages/', 1)[-1]
            if kind not in ('BINARY', 'EXTENSION', 'SYMLINK') or not (SELECT.search(dest) or SELECT.search(source_name)):
                continue
            key = PurePosixPath(_safe(dest).casefold())
            if key in names or len(names) >= 512:
                raise PreflightError('Duplicate or excessive Qt inputs')
            names.add(key)
            if kind == 'SYMLINK':
                aliases[dest] = _safe(src)
                continue
            path = Path(src)
            if str(path) != str(src) or path in inputs:
                raise PreflightError('Invalid or repeated Qt source')
            inputs[path] = dest, kind
        if (not inputs or any(destinations[name] != 1 for name in names)
                or any(parent in destinations for name in names for parent in name.parents)
                or any(parent in names for dest in destinations for parent in dest.parents)):
            raise PreflightError('Empty or conflicting Qt selection')
        sources = tuple((path, _snapshot(path)) for path in sorted(inputs, key=inputs.__getitem__))
        records = _records(set(inputs), pins)
        counts: Counter[str] = Counter()
        entries = []
        for path, before in sources:
            dest, kind = inputs[path]
            record = records[path]
            with path.open('rb') as stream:
                opened = os.fstat(stream.fileno())
                if _stamp(opened) != before:
                    raise PreflightError('Replaced Qt input')
                data = stream.read(before[2] + 1)
                finished = os.fstat(stream.fileno())
                if (_stamp(finished) != before or finished.st_ctime_ns != opened.st_ctime_ns
                        or _snapshot(path) != before):
                    raise PreflightError('Unstable Qt input')
            digest = hashlib.sha256(data)
            encoded = base64.urlsafe_b64encode(digest.digest()).decode().rstrip('=')
            architectures = _architectures(data)
            if (len(data) != before[2] or record.size != str(len(data)) or record.digest != 'sha256=' + encoded
                    or arch not in architectures):
                raise PreflightError('Qt input does not match RECORD or target')
            counts[record.owner] += 1
            entries.append({'destination': dest, 'kind': kind, 'source': record.relative,
                            'distribution': record.owner, 'version': pins[record.owner], 'size': len(data),
                            'sha256': digest.hexdigest(), 'architectures': architectures})
        if set(counts) != set(OWNERS.values()):
            raise PreflightError('Incomplete Qt selection')
        report = {'schema': 1, 'target': target, 'architecture': arch, 'tag': tag, 'revision': revision,
                  'run_id': run, 'run_attempt': attempt, 'pyinstaller': pins['PyInstaller'],
                  'counts': dict(counts, aliases=len(aliases)), 'inputs': entries, 'aliases': aliases}
        raw = (json.dumps(report, sort_keys=True, indent=2) + '\n').encode('ascii')
        if len(raw) > 1 << 20:
            raise PreflightError('Oversized Qt input report')
        return Report(raw, sources)
    except (OSError, ValueError, TypeError, KeyError, ImportError, RuntimeError, csv.Error, struct.error,
            subprocess.SubprocessError):
        raise PreflightError('Cannot verify installed Qt inputs') from None
