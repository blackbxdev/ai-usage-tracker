import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from ai_usage_tracker.version import VERSION
from tools.packaging import base_library_evidence as evidence
from tools.packaging import dmg, inventory, nsis
from tools.packaging.preflight import PreflightError


class BaseLibraryEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.root / 'inventory.json'
        self.report = self.root / 'base-library-evidence.json'
        self.tag = 'v' + VERSION
        self.enterContext(patch.dict(os.environ, DESKTOP_INVENTORY=str(self.source),
                                     DESKTOP_BASE_LIBRARY_EVIDENCE='1'))
        self.enterContext(patch.object(inventory, 'revision', return_value='a' * 40))
        self.enterContext(patch.object(inventory, 'provenance', return_value={}))

    def freeze(self, target: str, tag: str, directory: Path) -> Path:
        mac = target.startswith('macos')
        app = directory / 'dist' / ('AI Usage Tracker.app' if mac else 'AI Usage Tracker')
        archive = app / ('Contents/Resources' if mac else '_internal') / 'base_library.zip'
        archive.parent.mkdir(parents=True)
        with ZipFile(archive, 'w') as fixture:
            fixture.writestr('z.pyc', b'fixture')
            fixture.writestr('a/__init__.pyc', b'fixture')
        return app

    def test_normal_windows_build_records_before_return(self) -> None:
        def compile_setup(directory: Path, version: str) -> None:
            (directory / 'setup.exe').write_bytes(b'MZ' + bytes(65536))

        with (patch.object(nsis, 'preflight', return_value='test.exe'),
              patch.object(nsis.freeze, 'checked_target'), patch.object(nsis.freeze, 'build', self.freeze),
              patch.object(nsis, 'compile_setup', compile_setup)):
            nsis.build(self.tag, self.root / 'build')
        self.assertEqual(json.loads(self.report.read_bytes())['archive']['path'], '_internal/base_library.zip')

    def test_mac_records_original_before_cleanup(self) -> None:
        def package(image: Path, app: Path, arch: str) -> None:
            image.write_bytes(b'fake')

        for target in ('macos-x64', 'macos-arm64'):
            with (self.subTest(target=target), patch.object(dmg, 'preflight', return_value='test.dmg'),
                  patch.object(dmg.freeze, 'native_target', return_value=target),
                  patch.object(dmg.freeze, 'build', self.freeze), patch.object(dmg, '_package', package),
                  patch.object(dmg.installed, 'verify'), patch.object(dmg, '_publish', Path.rename)):
                dmg.build(target, self.tag, self.root / target)
                data = json.loads(self.report.read_bytes())
                self.assertEqual(data['target'], target)
                self.assertEqual(data['archive']['path'], 'Contents/Resources/base_library.zip')
                self.source.unlink()
                self.report.unlink()

    def fixture(self) -> Path:
        app = self.freeze(nsis.TARGET, self.tag, self.root / 'build/freeze')
        inventory.capture(app, nsis.TARGET, self.tag)
        return app

    def test_mac_frameworks_alias_is_not_a_file_candidate(self) -> None:
        target = 'macos-arm64'
        app = self.freeze(target, self.tag, self.root / 'build/freeze')
        entries = inventory.scan(app, mac=True)
        entries.append({'path': 'Contents/Frameworks/base_library.zip', 'roles': ['opaque-archive'],
                        'target': '../Resources/base_library.zip'})
        self.source.write_bytes(inventory.render(entries, target, self.tag))
        evidence.record(app, target, self.tag)
        self.assertEqual(json.loads(self.report.read_bytes())['archive']['path'], 'Contents/Resources/base_library.zip')

    def test_deterministic_directory_only_report(self) -> None:
        app = self.fixture()
        raw = self.source.read_bytes() + b' \n'
        self.source.write_bytes(raw)
        archive = (app / '_internal/base_library.zip').read_bytes()
        with patch.object(ZipFile, 'open', side_effect=AssertionError):
            evidence.record(app, nsis.TARGET, self.tag)
            first = self.report.read_bytes()
            self.report.unlink()
            evidence.record(app, nsis.TARGET, self.tag)
        self.assertEqual(self.source.read_bytes(), raw)
        self.assertEqual(self.report.read_bytes(), first)
        self.assertEqual(json.loads(first), {
            'schema': 1, 'target': nsis.TARGET, 'tag': self.tag, 'revision': 'a' * 40,
            'intended_artifact': json.loads(raw)['intended_artifact'],
            'inventory_sha256': hashlib.sha256(raw).hexdigest(),
            'archive': {'path': '_internal/base_library.zip', 'size': len(archive),
                        'sha256': hashlib.sha256(archive).hexdigest()},
            'module_count': 1, 'package_count': 1,
            'entries': [{'name': 'a', 'kind': 'package'}, {'name': 'z', 'kind': 'module'}],
        })

    def test_requires_explicit_opt_in_and_inventory(self) -> None:
        app = self.fixture()
        with patch.dict(os.environ):
            del os.environ[evidence.FLAG]
            evidence.record(app, nsis.TARGET, self.tag)
            self.assertFalse(self.report.exists())
        self.source.unlink()
        with self.assertRaises(PreflightError):
            evidence.record(app, nsis.TARGET, self.tag)
        del os.environ['DESKTOP_INVENTORY']
        with self.assertRaises(PreflightError):
            evidence.record(app, nsis.TARGET, self.tag)

    def test_rejects_mismatch_and_ambiguity(self) -> None:
        app = self.fixture()
        raw = self.source.read_bytes()
        original = json.loads(raw)
        entry = original['entries'][0]
        changes = [{'schema': True}, {'target': 'macos-x64'}, {'tag': 'v0.0.1'}, {'revision': 'b' * 40},
                   {'intended_artifact': 'wrong'}, {'entries': []}, {'entries': [entry, entry]},
                   {'entries': [entry, dict(entry, path='other/base_library.zip')]},
                   {'entries': [entry, dict(entry, path='../unsafe')]}]
        for change in ({'size': True}, {'size': entry['size'] + 1}, {'sha256': '0' * 64},
                       {'target': 'alias'}, {'path': '_internal/BASE_LIBRARY.zip'}):
            changes.append({'entries': [entry | change]})
        for change in changes:
            with self.subTest(change=change), self.assertRaises(PreflightError):
                self.source.write_bytes(json.dumps(original | change).encode())
                evidence.record(app, nsis.TARGET, self.tag)
        self.source.write_bytes(b'{"schema":1,' + raw[1:])
        with self.assertRaises(PreflightError):
            evidence.record(app, nsis.TARGET, self.tag)
        self.assertFalse(self.report.exists())

    def test_rejects_build_destinations_and_existing_reports(self) -> None:
        app = self.fixture()
        for parent in (app, self.root / 'build'):
            source = parent / self.source.name
            source.write_bytes(self.source.read_bytes())
            with patch.dict(os.environ, DESKTOP_INVENTORY=str(source)), self.assertRaises(PreflightError):
                evidence.record(app, nsis.TARGET, self.tag)
            self.assertFalse((parent / self.report.name).exists())
        for path in (self.report, self.root / self.report.name.upper()):
            path.write_bytes(b'existing')
            with self.assertRaises(PreflightError):
                evidence.record(app, nsis.TARGET, self.tag)
            self.assertEqual(path.read_bytes(), b'existing')
            path.unlink()

    def test_rejects_linked_inputs(self) -> None:
        app = self.fixture()
        for path in (self.source, app / '_internal/base_library.zip'):
            alias = self.root / 'alias'
            os.link(path, alias)
            with self.assertRaises(PreflightError):
                evidence.record(app, nsis.TARGET, self.tag)
            alias.unlink()
        self.assertFalse(self.report.exists())
