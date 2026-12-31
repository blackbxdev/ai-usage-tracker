"""PR-only observations at PyInstaller 6.19.0 building/osx.py:636-684."""

import hashlib
import json
import os
import struct
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Final, TypedDict
from unittest.mock import patch

from tools.packaging import inventory, macos_qt_inputs as qt
from tools.packaging.preflight import PreflightError

PREFIX: Final = 'Contents/Frameworks/'
HANDOFF: Final = 'macos-qt-bundle.sha256'
BASELINE: Final = {'PySide6-Essentials': 33, 'shiboken6': 2, 'aliases': 0}
IDENTITY: Final = ('target', 'architecture', 'tag', 'revision', 'run_id', 'run_attempt', 'pyinstaller')
OPTIONS: Final = {'use_strip', 'use_upx', 'upx_exclude', 'target_arch', 'codesign_identity',
                  'entitlements_file', 'strict_arch_validation'}


class Fingerprint(TypedDict):
    size: int
    sha256: str


def _read(path: Path, limit: int) -> bytes:
    before = qt._snapshot(path)
    if before[2] > limit:
        raise PreflightError('Oversized bundle evidence')
    with path.open('rb') as stream:
        if qt._stamp(os.fstat(stream.fileno())) != before:
            raise PreflightError('Replaced bundle file')
        data = stream.read(before[2] + 1)
        if (len(data) != before[2] or qt._stamp(os.fstat(stream.fileno())) != before
                or qt._snapshot(path) != before):
            raise PreflightError('Unstable bundle file')
    return data


def _fingerprint(path: Path, arch: str) -> Fingerprint:
    data = _read(path, 256 << 20)
    try:
        if qt._architectures(data) != [arch]:
            raise PreflightError('Unexpected bundle architecture')
    except (struct.error, KeyError):
        raise PreflightError('Invalid bundle architecture') from None
    return {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


class Trace:
    def __init__(self, report: qt.Report, app: Path) -> None:
        self.report = report
        self.app = app
        source = json.loads(report.raw)
        if source['pyinstaller'] != '6.19.0' or source['counts'] != BASELINE:
            raise PreflightError('Review changed freezer or native Qt selection')
        self.identity = {key: source[key] for key in IDENTITY}
        self.entries = {qt._safe(row['destination']): row for row in source['inputs']}
        self.sources = dict(zip(self.entries, report.sources, strict=True))
        self.returned: dict[str, Fingerprint] = {}
        self.final: dict[str, Fingerprint] = {}
        self.complete = False

    def _check_source(self, dest: str, src: str) -> None:
        path, stamp = self.sources[dest]
        if (str(path) != str(src) or qt._snapshot(path) != stamp
                or hashlib.sha256(_read(path, 256 << 20)).hexdigest() != self.entries[dest]['sha256']
                or qt._snapshot(path) != stamp):
            raise PreflightError('BUNDLE source differs from Qt input')

    def _copies(self) -> dict[str, Fingerprint]:
        return {dest: _fingerprint(self.app / PREFIX / dest, self.identity['architecture'])
                for dest in self.entries}

    @contextmanager
    def observe(self, osx: ModuleType) -> Iterator[None]:
        process = osx.process_collected_binary
        sign = osx.osxutils.sign_binary
        pending = 0
        deep_calls = 0
        seen: set[str] = set()

        def processing(*args, **kwargs):
            nonlocal pending
            pending += 1
            src, dest = args
            key = os.path.normpath(dest).casefold()
            if (key in seen or deep_calls or set(kwargs) != OPTIONS
                    or kwargs['target_arch'] != self.identity['architecture']
                    or kwargs['codesign_identity'] is not None or kwargs['entitlements_file'] is not None):
                raise PreflightError('Unexpected BUNDLE processing call')
            seen.add(key)
            selected = dest in self.entries
            if selected:
                if kwargs['strict_arch_validation'] is not (self.entries[dest]['kind'] == 'EXTENSION'):
                    raise PreflightError('Changed Qt input kind')
                self._check_source(dest, src)
            elif (qt.SELECT.search(dest) or qt.SELECT.search(str(src).rsplit('/site-packages/', 1)[-1])
                  or any(Path(src) == path for path, _ in self.report.sources)):
                raise PreflightError('Unmatched Qt processing call')
            result = process(*args, **kwargs)
            if selected:
                self._check_source(dest, src)
                self.returned[dest] = _fingerprint(Path(result), self.identity['architecture'])
            pending -= 1
            return result

        def signing(*args, **kwargs):
            # building/utils.py:328 may also sign cache files through this module.
            # Forward even if the pre-sign observation fails. Never retry. Keep a
            # pending count because upstream can swallow exceptions from either call.
            nonlocal pending, deep_calls
            pending += 1
            deep = args == (str(self.app), None, None) and kwargs.keys() == {'deep'} and kwargs['deep'] is True
            try:
                if deep:
                    deep_calls += 1
                    if deep_calls != 1 or self.returned.keys() != self.entries.keys() or self._copies() != self.returned:
                        raise PreflightError('Incomplete or changed pre-sign copies')
                elif kwargs or len(args) != 3 or args[1:] != (None, None) or str(args[0]) == str(self.app):
                    raise PreflightError('Unexpected signing call')
            finally:
                result = sign(*args, **kwargs)
            if deep:
                self.final = self._copies()
            pending -= 1
            return result

        with patch.object(osx, 'process_collected_binary', processing), patch.object(osx.osxutils, 'sign_binary', signing):
            yield
            if (pending or deep_calls != 1 or not self.final or osx.process_collected_binary is not processing
                    or osx.osxutils.sign_binary is not signing):
                raise PreflightError('Missing or failed BUNDLE observations')
        self.complete = True

    def publish(self) -> None:
        if not self.complete or self._copies() != self.final:
            raise PreflightError('Missing or changed post-sign copies')
        entries = inventory.scan(self.app, mac=True)
        files = {e['path']: e for e in entries if 'sha256' in e}
        if len({e['path'].casefold() for e in entries}) != len(entries):
            raise PreflightError('Ambiguous bundle inventory')
        paths = {PREFIX + d for d in self.entries}
        for name in files.keys() - paths:
            if qt.SELECT.search(name):
                if (not name.endswith(('.qm', '/Info.plist', '/_CodeSignature/CodeResources'))
                        or _read(self.app / name, 16 << 20)[:4] in (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xca\xfe\xba\xbf')):
                    raise PreflightError('Review additional Qt output')
        rows = []
        for dest, row in sorted(self.entries.items()):
            name = PREFIX + dest
            if name not in files or any(files[name].get(k) != v for k, v in self.final[dest].items()):
                raise PreflightError('Inventory differs from post-sign copy')
            rows.append({'path': name, 'source': row['source'], 'kind': row['kind'],
                         'input': {'size': row['size'], 'sha256': row['sha256']},
                         'returned_and_pre_sign': self.returned[dest], 'post_sign_and_inventory': self.final[dest]})
        # dmg.py checks this canonical digest against the actual raw bytes after capture.
        expected = inventory.render(entries, self.identity['target'], self.identity['tag'])
        if json.loads(expected)['revision'] != self.identity['revision']:
            raise PreflightError('Changed inventory revision')
        document = {'schema': 1, **self.identity, 'entries': rows,
                    'scope': 'BUNDLE processor calls and returns (possibly cached), copies around one successful '
                             'ad hoc deep sign call. No proof of individual rewrites, wheel members or signature validity.',
                    'qt_inputs_sha256': hashlib.sha256(self.report.raw).hexdigest(),
                    'inventory_sha256': hashlib.sha256(expected).hexdigest()}
        raw = (json.dumps(document, sort_keys=True, indent=2) + '\n').encode('ascii')
        if len(raw) > 1 << 20:
            raise PreflightError('Oversized bundle report')
        try:
            with (self.app.parents[1] / HANDOFF).open('xb') as stream:
                stream.write(hashlib.sha256(raw).digest())
        except OSError:
            raise PreflightError('Cannot create private Qt bundle digest') from None
        qt.Report(raw, self.report.sources).publish(self.app.parent, bundle=True)


def verify(app: Path, target: str, tag: str) -> None:
    path = Path(os.environ['DESKTOP_INVENTORY'])
    raw = _read(path, 16 << 20)
    inputs = _read(path.with_name(qt.REPORT), 1 << 20)
    try:
        expected = _read(app.parents[1] / HANDOFF, 32)
        trace = _read(path.with_name(qt.BUNDLE_REPORT), 1 << 20)
    except OSError:
        raise PreflightError('Cannot read Qt bundle trace or private digest') from None
    if hashlib.sha256(trace).digest() != expected:
        raise PreflightError('Qt bundle trace changed before packaging')
    report = json.loads(trace)
    source = json.loads(inputs)
    if (report['schema'] != 1 or any(report[key] != source[key] for key in IDENTITY)
            or report['target'] != target or report['tag'] != tag or report['revision'] != inventory.revision()
            or raw != inventory.render(inventory.scan(app, mac=True), target, tag)
            or report['inventory_sha256'] != hashlib.sha256(raw).hexdigest()
            or report['qt_inputs_sha256'] != hashlib.sha256(inputs).hexdigest()
            or report['run_id'] != os.environ['GITHUB_RUN_ID'] or report['run_attempt'] != os.environ['GITHUB_RUN_ATTEMPT']):
        raise PreflightError('Qt bundle evidence changed before packaging')
