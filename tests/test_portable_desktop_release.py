import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_usage_tracker.updates import desktop_index
from tools.packaging import desktop_release, inventory, package_evidence
from tools.packaging.preflight import TARGETS, artifact_name


TAG = 'v3.0.0'
REVISION = 'ab' * 20


class DesktopReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.stages = self.prepare(TAG)
        directory = self.stages['windows-x64']
        self.report = directory / 'package-evidence.json'
        self.source = directory / 'inventory.json'
        self.installer = directory / artifact_name('windows-x64', TAG)

    def prepare(self, tag: str) -> dict[str, Path]:
        stages = {}
        for target in TARGETS:
            directory = self.root / tag / target
            directory.mkdir(parents=True)
            stages[target] = directory
            name = artifact_name(target, tag)
            (directory / name).write_bytes(target.encode() * 16000)
            data = dict(schema=1, tag=tag, revision=REVISION, target=target,
                        intended_artifact=name, entries=[{'path': 'synthetic'}])
            (directory / 'inventory.json').write_bytes(json.dumps(data).encode() + b'\r\n')
            with patch.object(package_evidence, 'VERSION', tag[1:]), patch.object(
                    inventory, 'revision', return_value=REVISION):
                package_evidence.record(target, directory, directory)
        return stages

    def test_producer_round_trip_in_any_order(self) -> None:
        for tag, channel in ((TAG, 'stable'), ('v3.1.0-beta.2', 'beta')):
            stages = self.stages if tag == TAG else self.prepare(tag)
            raw = desktop_release.assemble(tag, REVISION, stages)
            index = desktop_index.parse(raw)
            self.assertEqual((index.tag, index.commit, index.channel), (tag, REVISION, channel))
            self.assertEqual(raw, desktop_release.assemble(tag, REVISION, dict(reversed(stages.items()))))
            for target, directory in stages.items():
                name = artifact_name(target, tag)
                data = (directory / name).read_bytes()
                expected = desktop_index.Asset(name, len(data), hashlib.sha256(data).hexdigest())
                self.assertEqual(index.assets[target], expected)

    def reject(self) -> None:
        with self.assertRaises(ValueError):
            desktop_release.assemble(TAG, REVISION, self.stages)

    def test_independent_expectations_and_exact_target_set(self) -> None:
        for tag, revision in [('v3.0.1', REVISION), ('../bad', REVISION), (TAG, 'a' * 40),
                              (TAG, REVISION.upper()), (TAG, REVISION[:7])]:
            with self.subTest(tag=tag, revision=revision), self.assertRaises(ValueError):
                desktop_release.assemble(tag, revision, self.stages)
        partial = self.stages.copy()
        partial.pop('macos-x64')
        for stages in (partial, self.stages | {'linux': self.root},
                       self.stages | {'macos-x64': self.stages['macos-arm64']}):
            with self.assertRaises(ValueError):
                desktop_release.assemble(TAG, REVISION, stages)

    def test_report_fields_and_types(self) -> None:
        original = json.loads(self.report.read_bytes())
        for key in original:
            with self.subTest(missing=key):
                changed = original.copy()
                del changed[key]
                self.report.write_bytes(json.dumps(changed).encode())
                self.reject()
        for key, value in [('extra', None), ('schema', True), ('schema', 1.0), ('target', 'macos-x64'),
                           ('tag', 'v3.0.0-beta.1'), ('revision', '0' * 40), ('filename', '../other.exe'),
                           ('installer_bytes', float(original['installer_bytes'])), ('installer_bytes', True),
                           ('installer_bytes', desktop_index.MAX_ASSET_BYTES + 1), ('installer_sha256', None),
                           ('installer_sha256', 'A' * 64), ('inventory_sha256', 'a' * 64)]:
            with self.subTest(field=key, value=value):
                self.report.write_bytes(json.dumps(original | {key: value}).encode())
                self.reject()

    def reject_inventory(self, raw: bytes) -> None:
        report = json.loads(self.report.read_bytes())
        report['inventory_sha256'] = hashlib.sha256(raw).hexdigest()
        self.report.write_bytes(json.dumps(report).encode())
        self.source.write_bytes(raw)
        self.reject()

    def test_inventory_identity_even_with_matching_digest(self) -> None:
        original = json.loads(self.source.read_bytes())
        for key, value in [('schema', True), ('target', 'macos-arm64'), ('tag', 'v3.0.1'),
                           ('revision', '0' * 40), ('intended_artifact', 'other.exe'),
                           ('entries', []), ('entries', {}), ('entries', [None])]:
            with self.subTest(field=key, value=value):
                self.reject_inventory(json.dumps(original | {key: value}).encode())

    def test_rejects_malformed_and_duplicate_json(self) -> None:
        raw = self.source.read_bytes()
        report = self.report.read_bytes()
        for bad in (b'[]', b'{', b'\xff', b'[' * 3000, b'{"schema":1,' + report[1:]):
            self.report.write_bytes(bad)
            self.reject()
        self.report.write_bytes(report)
        for bad in (b'[]', b'\xff', b'{"tag":"wrong",' + raw[1:],
                    raw.replace(b'"path":', b'"path":0,"path":'), b'{"extra":NaN,' + raw[1:]):
            self.reject_inventory(bad)

    def test_exact_raw_bytes_and_installer_eof(self) -> None:
        raw = self.source.read_bytes()
        self.source.write_bytes(raw.rstrip())
        self.reject()
        self.source.write_bytes(raw)
        data = self.installer.read_bytes()
        for changed in (data[:-1], data + b'x', b'x' + data[1:]):
            self.installer.write_bytes(changed)
            self.reject()

    def test_missing_extra_empty_directory_and_linked_inputs(self) -> None:
        extra = self.report.parent / 'other.EXE'
        extra.touch()
        self.reject()
        extra.unlink()
        for path in (self.report, self.source, self.installer):
            with self.subTest(name=path.name):
                backup = path.rename(self.root / 'backup')
                self.reject()
                path.mkdir()
                self.reject()
                path.rmdir()
                path.touch()
                self.reject()
                path.unlink()
                path.hardlink_to(backup)
                self.reject()
                path.unlink()
                if os.name != 'nt':
                    path.symlink_to(backup)
                    self.reject()
                    path.unlink()
                backup.rename(path)

    def test_bounded_metadata_and_streamed_installers(self) -> None:
        with patch.object(desktop_release, 'verify_asset', wraps=desktop_release.verify_asset) as verify:
            desktop_release.assemble(TAG, REVISION, self.stages)
            self.assertEqual(verify.call_count, 3)
            for call in verify.call_args_list:
                stream = call.args[0]
                self.assertTrue(stream.closed)
                self.assertIn(Path(stream.name).parent, self.stages.values())
        for path, limit in ((self.report, desktop_release.MAX_REPORT_BYTES),
                            (self.source, desktop_release.MAX_INVENTORY_BYTES)):
            original = path.read_bytes()
            with path.open('ab') as stream:
                stream.truncate(limit + 1)
            with self.assertRaisesRegex(ValueError, 'Oversized'):
                desktop_release.assemble(TAG, REVISION, self.stages)
            path.write_bytes(original)
