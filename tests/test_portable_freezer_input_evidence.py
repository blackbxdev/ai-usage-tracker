import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ai_usage_tracker.version import VERSION
from tools.packaging import dmg, freeze, freezer_inputs, inventory, nsis, package_evidence
from tools.packaging import freezer_input_evidence as evidence
from tools.packaging.preflight import PreflightError


class FreezerEvidenceTests(unittest.TestCase):
    tag = 'v' + VERSION

    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.source = self.root / 'inventory.json'
        self.report = self.root / evidence.REPORT
        self.enterContext(patch.dict(os.environ, DESKTOP_INVENTORY=str(self.source),
                                     DESKTOP_FREEZER_INPUT_EVIDENCE='1', GITHUB_RUN_ID='123', GITHUB_RUN_ATTEMPT='2'))
        self.enterContext(patch.object(inventory, 'revision', return_value='a' * 40))
        self.enterContext(patch.object(inventory, 'provenance', return_value={'PyInstaller': '6.19.0'}))
        self.enterContext(patch.object(freezer_inputs.metadata, 'version', return_value='6.19.0'))

    def fixture(self, target: str = nsis.TARGET) -> Path:
        build = self.root / target / 'freeze'
        self.inputs = build / 'work/desktop' / freezer_inputs.REPORT
        self.inputs.parent.mkdir(parents=True)
        self.inputs.write_bytes(freezer_inputs.Build(target, self.tag).encode(
            [('a.b', '/private/source', 'PYMODULE-1'), ('c', '-', 'PYMODULE')],
            [('z', '-', 'PYSOURCE'), ('a', '-', 'PYSOURCE-2'), ('launcher', '-', 'PYSOURCE')]))
        app = build / 'dist' / (dmg.APP if target.startswith('macos') else freeze.NAME)
        app.mkdir(parents=True)
        (app / 'payload').write_bytes(b'fixture')
        inventory.capture(app, target, self.tag)
        return app

    def test_joins_final_package_by_raw_inventory_digest_and_identity(self) -> None:
        for target in (nsis.TARGET, 'macos-arm64', 'macos-x64'):
            with self.subTest(target=target):
                app = self.fixture(target)
                raw = self.inputs.read_bytes()
                inputs = json.loads(raw)
                (app.parents[2] / inputs['artifact']).write_bytes(b'installer')
                evidence.record(app, target, self.tag)
                first = self.report.read_bytes()
                self.report.unlink()
                evidence.record(app, target, self.tag)
                self.assertEqual(first, self.report.read_bytes())
                package_evidence.record(target, app.parents[2], self.root)
                final = self.root / 'package-evidence.json'
                package = json.loads(final.read_bytes())
                self.assertEqual(json.loads(first), {
                    'schema': 1, 'revision': package['revision'], 'target': package['target'], 'tag': package['tag'],
                    'intended_artifact': package['filename'], 'inventory_sha256': package['inventory_sha256'],
                    'freezer_inputs_sha256': hashlib.sha256(raw).hexdigest(), 'run_id': '123', 'run_attempt': '2',
                    **{key: inputs[key] for key in ('python', 'pyinstaller', 'counts', 'pyz', 'scripts')},
                })
                self.assertNotIn(b'/private', first)
                for path in (self.source, self.report, final):
                    path.unlink()

    def test_only_requests_collection_when_enabled(self) -> None:
        args = (nsis.TARGET, self.tag, self.root)
        with patch.object(freeze, 'build') as build:
            evidence.build(*args)
            build.assert_called_once_with(*args, freezer_inputs=True)
            del os.environ[evidence.FLAG]
            evidence.build(*args)
            build.assert_called_with(*args)
            evidence.record(self.root, nsis.TARGET, self.tag)
            self.assertFalse(self.report.exists())

    def test_rejects_noncanonical_or_unsafe_constructor_inputs(self) -> None:
        app = self.fixture()
        data = json.loads(self.inputs.read_bytes())
        a, b = data['pyz']
        for change in ({'schema': True}, {'python': '0'}, {'pyinstaller': '0'}, {'role': 'probe'},
                       {'tag': 'v0.0.1'}, {'artifact': 'other'}, {'target': 'macos-x64'}, {'source': '/local'},
                       {'counts': {'pyz': 2, 'scripts': 2}}, {'scripts': data['scripts'][::-1]},
                       {'pyz': [b, a]}, {'pyz': [a, dict(b, name='A.B')]}, {'pyz': [dict(a, name='../a'), b]},
                       {'pyz': [a, dict(b, kind='PYSOURCE')]}):
            with self.subTest(change=change), self.assertRaises(PreflightError):
                self.inputs.write_bytes((json.dumps(data | change, sort_keys=True, separators=(',', ':')) + '\n').encode())
                evidence.record(app, nsis.TARGET, self.tag)
        self.assertFalse(self.report.exists())

    def test_rejects_inventory_mismatch(self) -> None:
        app = self.fixture()
        data = json.loads(self.source.read_bytes())
        entry = data['entries'][0]
        for change in ({'revision': 'b' * 40}, {'target': 'macos-arm64'}, {'intended_artifact': 'other'},
                       {'entries': []}, {'entries': [entry, entry]}, {'entries': [dict(entry, path='../other')]},
                       {'entries': [dict(entry, sha256='z' * 64)]}):
            with self.subTest(change=change), self.assertRaises(PreflightError):
                self.source.write_bytes((json.dumps(data | change, sort_keys=True, indent=2) + '\n').encode())
                evidence.record(app, nsis.TARGET, self.tag)
        self.assertFalse(self.report.exists())

    def test_rejects_invalid_run_and_attempt(self) -> None:
        app = self.fixture()
        for key in ('GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT'):
            with patch.dict(os.environ, {key: '0'}), self.assertRaises(PreflightError):
                evidence.record(app, nsis.TARGET, self.tag)

    def test_requires_bounded_regular_inputs(self) -> None:
        app = self.fixture()
        for path in (self.inputs, self.source):
            raw = path.read_bytes()
            alias = self.root / 'alias'
            os.link(path, alias)
            with self.assertRaises(PreflightError):
                evidence.record(app, nsis.TARGET, self.tag)
            alias.unlink()
            path.unlink()
            with self.assertRaises(PreflightError):
                evidence.record(app, nsis.TARGET, self.tag)
            with path.open('wb') as stream:
                stream.truncate(17 * 1024 * 1024)
            with self.assertRaises(PreflightError):
                evidence.record(app, nsis.TARGET, self.tag)
            path.write_bytes(raw)
        self.assertFalse(self.report.exists())

    def test_protects_existing_and_future_outputs(self) -> None:
        app = self.fixture()
        collision = self.root / evidence.REPORT.upper()
        with (patch.object(dmg, 'preflight', return_value='fixture.dmg'),
              patch.object(freeze, 'native_target', return_value='macos-x64'),
              patch.object(freeze, 'build', side_effect=AssertionError), self.assertRaises(PreflightError)):
            dmg.build('macos-x64', self.tag, collision)
        collision.write_bytes(b'existing')
        with self.assertRaises(PreflightError):
            evidence.record(app, nsis.TARGET, self.tag)
        self.assertEqual(collision.read_bytes(), b'existing')
        internal = app / 'inventory.json'
        internal.write_bytes(self.source.read_bytes())
        with patch.dict(os.environ, DESKTOP_INVENTORY=str(internal)), self.assertRaises(PreflightError):
            evidence.record(app, nsis.TARGET, self.tag)
