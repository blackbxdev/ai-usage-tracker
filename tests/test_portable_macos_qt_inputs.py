import base64
import hashlib
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tools.packaging import freeze, macos_qt_inputs as qt
from tools.packaging.preflight import PreflightError


ARM = struct.pack('<8I', 0xfeedfacf, 0x100000c, 0, 6, 0, 0, 0, 0)
INTEL = struct.pack('<8I', 0xfeedfacf, 0x1000007, 3, 6, 0, 0, 0, 0)
FAT = (struct.pack('>12I', 0xcafebabe, 2, 0x100000c, 0, 48, 32, 0, 0x1000007, 3, 80, 32, 0)
       + ARM + INTEL)


class QtInputs(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.site = self.root / 'site'
        self.dist = self.root / 'build/freeze/dist'
        self.dist.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, GITHUB_RUN_ID='12', GITHUB_RUN_ATTEMPT='3',
                                     DESKTOP_INVENTORY=str(self.root / 'inventory.json')))
        os.environ.pop('GITHUB_SHA', None)
        stdlib = [p for p in sys.path if not p.endswith(('site-packages', 'dist-packages'))]
        self.enterContext(patch.object(sys, 'path', [str(self.site), *stdlib]))
        self.toc: list[qt.Row] = []
        self.install('PyInstaller', '6.19.0')
        self.record = self.install('PySide6_Essentials', '6.10.2', 'PySide6/QtCore.abi3.so')
        self.install('shiboken6', '6.10.2', 'shiboken6/libshiboken6.dylib')
        self.source = Path(self.toc[0][1])

    def install(self, package: str, version: str, name: str = '') -> Path:
        info = self.site / f'{package}-{version}.dist-info'
        info.mkdir(parents=True)
        (info / 'METADATA').write_text(f'Name: {package}\nVersion: {version}\nSummary: PRIVATE\n')
        record = info / 'RECORD'
        if name:
            path = self.site / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(FAT)
            digest = base64.urlsafe_b64encode(hashlib.sha256(FAT).digest()).decode().rstrip('=')
            record.write_text(f'{name},sha256={digest},{len(FAT)}\n')
            self.toc.append((name, str(path), 'EXTENSION' if name.endswith('.so') else 'BINARY'))
        return record

    def capture(self) -> qt.Report:
        return qt.capture('macos-arm64', 'v2.3.0', self.toc)

    def test_both_targets_sorted_private_and_separate_aliases(self) -> None:
        self.toc.extend([('QtCore', self.toc[0][0], 'SYMLINK'), ('other', 'unselected', 'BINARY')])
        before = self.toc.copy()
        for target, arch in qt.ARCH.items():
            raw = qt.capture(target, 'v2.3.0', self.toc).raw
            self.assertEqual(raw, qt.capture(target, 'v2.3.0', self.toc[::-1]).raw)
            self.assertNotIn(str(self.root).encode(), raw)
            self.assertNotIn(b'PRIVATE', raw)
            data = json.loads(raw)
            self.assertEqual(data['counts'], {'PySide6-Essentials': 1, 'shiboken6': 1, 'aliases': 1})
            self.assertEqual(data['aliases'], {'QtCore': self.toc[0][0]})
            self.assertEqual((data['architecture'], data['run_id'], data['run_attempt']), (arch, '12', '3'))
            self.assertEqual(data['inputs'][0]['sha256'], hashlib.sha256(FAT).hexdigest())
            self.assertEqual(data['inputs'][1]['architectures'], ['arm64', 'x86_64'])
        self.assertEqual(self.toc, before)

    def test_source_selected_destination_conflicts_in_either_order(self) -> None:
        native, shiboken = self.toc
        for selected, other, kind in [('module.so', 'module.so', 'DATA'),
                                      ('module.so', 'MODULE.SO', 'BINARY'),
                                      ('module.so', 'MODULE.SO/sub/file', 'SYMLINK'),
                                      ('lib/sub/module.so', 'LIB', 'EXTENSION')]:
            rows = [(selected, *native[1:]), shiboken, ('QtAlias', selected, 'SYMLINK'),
                    (other, 'ignored', kind)]
            for reverse in (False, True):
                with self.subTest(selected=selected, other=other, reverse=reverse):
                    self.toc = rows[::-1] if reverse else rows.copy()
                    before = self.toc.copy()
                    with self.assertRaises(PreflightError):
                        self.capture()
                    self.assertEqual(self.toc, before)

    def test_unrelated_destinations_do_not_change_report(self) -> None:
        self.toc[0] = ('lib/module.so', *self.toc[0][1:])
        expected = self.capture().raw
        self.toc.extend([('lib/module.so.bak', 'ignored', 'BINARY'), ('lib/other', 'ignored', 'DATA')])
        before = self.toc.copy()
        self.assertEqual(self.capture().raw, expected)
        self.assertEqual(self.toc, before)

    def test_external_once(self) -> None:
        report = self.capture()
        with patch.dict(os.environ, DESKTOP_INVENTORY=str(self.dist / 'inventory.json')):
            with self.assertRaises(PreflightError):
                report.publish(self.dist)
        report.publish(self.dist)
        with self.assertRaises(PreflightError):
            report.publish(self.dist)
        self.assertEqual((self.root / qt.REPORT).read_bytes(), report.raw)
        self.assertFalse(list(self.dist.iterdir()))

    def test_mutation_before_publication(self) -> None:
        report = self.capture()
        self.source.write_bytes(FAT[:-1] + b'x')
        with self.assertRaises(PreflightError):
            report.publish(self.dist)
        self.assertFalse((self.root / qt.REPORT).exists())

    def test_windows_path_creation_time_differs_from_handle_change_time(self) -> None:
        info = self.source.lstat()
        path = Mock(st_mode=info.st_mode, st_nlink=1, st_size=info.st_size,
                    st_dev=1, st_ino=2, st_mtime_ns=3, st_birthtime_ns=4, st_ctime_ns=4)
        handle = Mock(st_mode=info.st_mode, st_nlink=1, st_size=info.st_size,
                      st_dev=1, st_ino=2, st_mtime_ns=3, st_birthtime_ns=4, st_ctime_ns=5)
        with patch.object(sys, 'platform', 'win32'):
            self.assertEqual(qt._stamp(path), qt._stamp(handle))
            for field in ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_birthtime_ns'):
                with self.subTest(field=field), patch.object(handle, field, 99):
                    self.assertNotEqual(qt._stamp(path), qt._stamp(handle))
        with patch.object(sys, 'platform', 'darwin'):
            self.assertNotEqual(qt._stamp(path), qt._stamp(handle))

    def test_link_or_nonregular_source(self) -> None:
        other = self.root / 'other'
        self.source.rename(other)
        if sys.platform == 'win32':
            self.source.mkdir()
        else:
            self.source.symlink_to(other)
        with self.assertRaises(PreflightError):
            self.capture()

    def test_same_size_digest_change(self) -> None:
        self.source.write_bytes(FAT[:-1] + b'x')
        with self.assertRaises(PreflightError):
            self.capture()

    def test_missing_duplicate_mismatching_or_unsafe_record(self) -> None:
        row = self.record.read_text()
        for bad in ('', row * 2, row.replace('sha256=', 'sha256=x'), row.replace(',112', ',111'),
                    row.lower(), 'dir/../' + row, row + row.lower()):
            self.record.write_text(bad)
            with self.subTest(bad=bad), self.assertRaises(PreflightError):
                self.capture()
        self.record.unlink()
        with self.assertRaises(PreflightError):
            self.capture()

    def test_second_owner_even_with_identical_hash(self) -> None:
        self.install('another', '1').write_bytes(self.record.read_bytes())
        with self.assertRaises(PreflightError):
            self.capture()

    def test_wrong_version(self) -> None:
        self.record.with_name('METADATA').write_text('Name: PySide6-Essentials\nVersion: 6.10.1\n')
        with self.assertRaises(PreflightError):
            self.capture()

    def test_same_suffix_different_root(self) -> None:
        name, _, kind = self.toc[0]
        other = self.root / name
        other.parent.mkdir()
        other.write_bytes(FAT)
        self.toc[0] = name, str(other), kind
        with self.assertRaises(PreflightError):
            self.capture()

    def test_empty_duplicate_case_and_escapes(self) -> None:
        for extra in ([], [self.toc[0]], [('QtAlias', '../secret', 'SYMLINK')],
                      [(self.toc[0][0].lower(), 'QtCore', 'SYMLINK')], [('/Qt', 'Qt', 'SYMLINK')]):
            with self.subTest(extra=extra), self.assertRaises(PreflightError):
                qt.capture('macos-arm64', 'v2.3.0', self.toc + extra if extra else [])

    def test_wrong_slice_even_with_matching_record(self) -> None:
        self.source.write_bytes(INTEL)
        digest = base64.urlsafe_b64encode(hashlib.sha256(INTEL).digest()).decode().rstrip('=')
        self.record.write_text(f'{self.toc[0][0]},sha256={digest},32\n')
        with self.assertRaises(PreflightError):
            self.capture()
        qt.capture('macos-x64', 'v2.3.0', self.toc)

    def test_bad_identity(self) -> None:
        for key in ('GITHUB_RUN_ATTEMPT', 'GITHUB_RUN_ID', 'GITHUB_SHA'):
            with patch.dict(os.environ, {key: 'invalid'}), self.assertRaises(PreflightError):
                self.capture()

    def test_smoke_and_windows_reject_opt_in(self) -> None:
        for target, smoke in [('macos-arm64', True), ('windows-x64', False)]:
            with self.assertRaisesRegex(PreflightError, 'normal macOS'):
                freeze.build(target, 'v2.3.0', self.dist, smoke=smoke, macos_qt_inputs=True)
