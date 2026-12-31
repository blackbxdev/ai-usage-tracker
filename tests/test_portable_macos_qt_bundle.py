import hashlib
import json
import os
import shutil
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from tests import test_portable_macos_qt_inputs as fixtures
from tools.packaging import freeze, inventory, macos_qt_bundle as bundle, macos_qt_inputs as qt
from tools.packaging.preflight import PreflightError


class Bundle(unittest.TestCase):
    def setUp(self) -> None:
        self.inputs = fixtures.QtInputs()
        self.addCleanup(self.inputs.doCleanups)
        self.inputs.setUp()
        self.root = self.inputs.root
        self.app = self.inputs.dist / (freeze.NAME + '.app')
        self.files = self.app / 'Contents/Frameworks'
        self.report = self.inputs.capture()
        self.cache = self.root / 'PRIVATE'
        self.cache.write_bytes(fixtures.ARM)
        self.process = Mock(return_value=str(self.cache))
        self.sign = Mock(return_value=None)
        self.osx = ModuleType('osx')
        self.osx.__dict__.update(process_collected_binary=self.process, osxutils=SimpleNamespace(sign_binary=self.sign))
        self.enterContext(patch.object(inventory, 'provenance', return_value={}))
        self.enterContext(patch.object(bundle, 'BASELINE', {'PySide6-Essentials': 1, 'shiboken6': 1, 'aliases': 0}))
        self.trace = bundle.Trace(self.report, self.app)
        self.first = self.files / self.inputs.toc[0][0]
        self.output = self.root / qt.BUNDLE_REPORT
        self.handoff = self.inputs.dist.parent / 'macos-qt-bundle.sha256'

    def copy(self, row: qt.Row) -> None:
        dest, src, kind = row
        result = self.osx.process_collected_binary(src, dest, use_strip=False, use_upx=False, upx_exclude=[],
                                                   target_arch='arm64', codesign_identity=None, entitlements_file=None,
                                                   strict_arch_validation=kind == 'EXTENSION')
        path = self.files / dest
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(result, path)

    def deep(self) -> None:
        self.osx.osxutils.sign_binary(str(self.app), None, None, deep=True)

    def build(self) -> None:
        with self.trace.observe(self.osx):
            for row in reversed(self.inputs.toc):
                self.copy(row)
            self.deep()

    def restored(self) -> None:
        self.assertIs(self.osx.process_collected_binary, self.process)
        self.assertIs(self.osx.osxutils.sign_binary, self.sign)
        self.assertFalse(self.output.exists())

    def test_observed_bytes_and_external_reports(self) -> None:
        self.sign.side_effect = lambda *a, **kw: self.first.write_bytes(fixtures.ARM + b'signed')
        self.build()
        self.restored()
        self.sign.assert_called_once_with(str(self.app), None, None, deep=True)
        self.assertEqual(self.process.call_count, 2)
        before = inventory.scan(self.app, mac=True)
        self.report.publish(self.inputs.dist)
        self.trace.publish()
        inventory.capture(self.app, 'macos-arm64', 'v2.3.0')
        bundle.verify(self.app, 'macos-arm64', 'v2.3.0')
        self.assertEqual(before, inventory.scan(self.app, mac=True))
        raw = self.output.read_bytes()
        for private in (b'PRIVATE', str(self.root).encode(), b'https:', b'GITHUB_'):
            self.assertNotIn(private, raw)
        data = json.loads(raw)
        self.assertEqual(data['qt_inputs_sha256'], hashlib.sha256(self.report.raw).hexdigest())
        self.assertEqual(len(data['entries']), 2)
        row = data['entries'][0]
        self.assertEqual(row['returned_and_pre_sign']['sha256'], hashlib.sha256(fixtures.ARM).hexdigest())
        self.assertEqual(row['post_sign_and_inventory']['size'], len(fixtures.ARM) + 6)
        with self.assertRaises(PreflightError):
            self.trace.publish()
        self.assertEqual(raw, self.output.read_bytes())
        for name in (qt.REPORT, 'inventory.json'):
            path = self.root / name
            original = path.read_bytes()
            path.write_bytes(original + b' ')
            with self.assertRaises(PreflightError):
                bundle.verify(self.app, 'macos-arm64', 'v2.3.0')
            path.write_bytes(original)

    def publish_reports(self) -> bytes:
        self.build()
        self.report.publish(self.inputs.dist)
        self.trace.publish()
        inventory.capture(self.app, 'macos-arm64', 'v2.3.0')
        return self.output.read_bytes()

    def test_reject_changed_trace_bytes(self) -> None:
        original = self.publish_reports()
        document = json.loads(original)
        rows = document['entries']
        changed = json.loads(original)['entries']
        changed[0]['returned_and_pre_sign']['sha256'] = '0' * 64
        for case, entries in [('empty', []), ('removed', rows[:-1]), ('duplicate', [rows[0], rows[0]]),
                              ('intermediate digest', changed), ('whitespace', rows)]:
            raw = (json.dumps(dict(document, entries=entries), sort_keys=True, indent=2) + '\n').encode()
            self.output.write_bytes(raw + b' ' if case == 'whitespace' else raw)
            with self.subTest(case=case), self.assertRaises(PreflightError):
                bundle.verify(self.app, 'macos-arm64', 'v2.3.0')
        self.output.write_bytes(original)
        bundle.verify(self.app, 'macos-arm64', 'v2.3.0')

    def test_require_exact_private_digest(self) -> None:
        original = self.publish_reports()
        digest = hashlib.sha256(original).digest()
        for value in (None, b'', digest[:-1], digest + b' ', hashlib.sha256(b'stale').digest()):
            if value is None:
                self.handoff.unlink(missing_ok=True)
            else:
                self.handoff.write_bytes(value)
            with self.subTest(size=None if value is None else len(value)), self.assertRaises(PreflightError):
                bundle.verify(self.app, 'macos-arm64', 'v2.3.0')
        self.handoff.write_bytes(digest)
        bundle.verify(self.app, 'macos-arm64', 'v2.3.0')

    def test_preexisting_handoff_is_not_reused(self) -> None:
        self.build()
        self.handoff.write_bytes(b'stale')
        with self.assertRaises(PreflightError):
            self.trace.publish()
        self.assertEqual(self.handoff.read_bytes(), b'stale')
        self.assertFalse(self.output.exists())

    def test_reject_swapped_aliased_and_duplicate_calls(self) -> None:
        dest, src, kind = self.inputs.toc[0]
        for row in [(dest, self.inputs.toc[1][1], kind), (dest, src, 'BINARY'),
                    ('../' + dest, src, kind), (dest.lower(), src, kind), self.inputs.toc[0]]:
            with self.subTest(row=row), self.assertRaises(PreflightError), self.trace.observe(self.osx):
                self.copy(row)
                self.copy(row)
                self.fail('unexpected processing')
            self.restored()

    def test_mutation_during_processing(self) -> None:
        def replace(*args, **kwargs):
            self.inputs.source.write_bytes(fixtures.ARM)
            return str(self.cache)
        self.process.side_effect = replace
        with self.assertRaises(PreflightError):
            self.build()
        self.restored()

    def test_wrong_slice(self) -> None:
        self.cache.write_bytes(fixtures.INTEL)
        with self.assertRaises(PreflightError):
            self.build()
        self.restored()

    def test_missing_sign(self) -> None:
        with self.assertRaises(PreflightError), self.trace.observe(self.osx):
            for row in self.inputs.toc:
                self.copy(row)
        self.sign.assert_not_called()
        self.restored()

    def test_missing_processor(self) -> None:
        with self.assertRaises(PreflightError), self.trace.observe(self.osx):
            self.copy(self.inputs.toc[0])
            self.deep()
        self.sign.assert_called_once()
        self.restored()

    def test_swallowed_sign_failure(self) -> None:
        self.sign.side_effect = SystemError('PRIVATE')
        with self.assertRaises(PreflightError), self.trace.observe(self.osx):
            for row in self.inputs.toc:
                self.copy(row)
            with self.assertRaises(SystemError):
                self.deep()
        self.sign.assert_called_once()
        self.restored()

    def test_pre_sign_byte_drift_still_forwards_once(self) -> None:
        with self.assertRaises(PreflightError), self.trace.observe(self.osx):
            for row in self.inputs.toc:
                self.copy(row)
            self.first.write_bytes(fixtures.ARM + b'drift')
            self.deep()
        self.sign.assert_called_once_with(str(self.app), None, None, deep=True)
        self.restored()

    def test_post_sign_change(self) -> None:
        self.build()
        self.first.write_bytes(fixtures.ARM + b'drift')
        with self.assertRaises(PreflightError):
            self.trace.publish()
        self.restored()

    def test_extra_native(self) -> None:
        self.build()
        (self.files / 'QtOther').write_bytes(fixtures.ARM)
        with self.assertRaises(PreflightError):
            self.trace.publish()
        self.restored()

    def test_disabled_freezer(self) -> None:
        for target, smoke in [('macos-arm64', False), ('macos-x64', True), ('windows-x64', False)]:
            with patch.multiple(freeze, checked_target=Mock(), dependencies=Mock(), verify=Mock()), \
                    patch.object(freeze.subprocess, 'run') as run:
                freeze.build(target, 'v2.3.0', self.root / target, smoke=smoke)
                self.assertNotIn('--macos-qt-inputs', run.call_args.args[0])

    def test_cache_sign_and_deep_sign_forwarded_separately(self) -> None:
        def process(*args, **kwargs):
            self.osx.osxutils.sign_binary(str(self.cache), None, None)
            return str(self.cache)
        self.process.side_effect = process
        self.build()
        self.restored()
        self.assertEqual(self.sign.call_count, 3)
        self.sign.assert_called_with(str(self.app), None, None, deep=True)

    def test_reject_output_inside_app(self) -> None:
        self.build()
        with patch.dict(os.environ, DESKTOP_INVENTORY=str(self.app / 'inventory.json')), self.assertRaises(PreflightError):
            self.trace.publish()
        self.assertFalse((self.app / qt.BUNDLE_REPORT).exists())
