import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ai_usage_tracker.version import VERSION
from tools.packaging import inventory
from tools.packaging.package_evidence import record
from tools.packaging.preflight import TARGETS, artifact_name


class PackageEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.build = self.root / 'NSIS build'
        self.build.mkdir()
        self.source = self.root / 'inventory.json'
        self.output = self.root / 'package-evidence.json'
        self.revision = inventory.revision()

    def prepare(self, target: str) -> Path:
        tag = 'v' + VERSION
        installer = self.build / artifact_name(target, tag)
        installer.write_bytes(b'payload\x00' * 140000)
        self.identity = dict(schema=1, target=target, tag=tag, revision=self.revision,
                             intended_artifact=installer.name)
        self.raw = json.dumps(dict(self.identity, entries=[{'path': 'private'}])).encode() + b'\r\n'
        self.source.write_bytes(self.raw)
        return installer

    def test_cli_records_only_expected_fields_and_raw_hashes(self) -> None:
        for target in TARGETS:
            with self.subTest(target=target):
                installer = self.prepare(target)
                subprocess.run([sys.executable, '-IB', 'tools/packaging/package_evidence.py', target,
                                self.build, self.root], check=True)
                expected = dict(self.identity)
                expected['filename'] = expected.pop('intended_artifact')
                expected.update(installer_bytes=installer.stat().st_size,
                                installer_sha256=hashlib.sha256(installer.read_bytes()).hexdigest(),
                                inventory_sha256=hashlib.sha256(self.raw).hexdigest())
                self.assertEqual(self.output.read_bytes(), (json.dumps(expected, sort_keys=True, indent=2) + '\n').encode())
                self.assertEqual(self.source.read_bytes(), self.raw)
                self.output.unlink()
                installer.unlink()

    def reject(self, target: str) -> None:
        with self.assertRaises((ValueError, OSError)):
            record(target, self.build, self.root)
        self.assertFalse(self.output.exists())

    def test_rejects_wrong_or_ambiguous_inventory(self) -> None:
        for target in TARGETS:
            installer = self.prepare(target)
            for key in self.identity:
                with self.subTest(target=target, key=key):
                    changed = dict(self.identity, entries=[{}])
                    changed[key] = True if key == 'schema' else 'wrong'
                    self.source.write_bytes(json.dumps(changed).encode())
                    self.reject(target)
            for raw in (b'[]', b'{', b'{"target":"wrong",' + self.raw[1:]):
                self.source.write_bytes(raw)
                self.reject(target)
            installer.unlink()

    def test_rejects_missing_empty_linked_and_ambiguous_inputs(self) -> None:
        for target in TARGETS:
            installer = self.prepare(target)
            for path in (installer, self.source):
                with self.subTest(target=target, name=path.name):
                    backup = path.rename(self.root / 'backup')
                    self.reject(target)
                    path.touch()
                    self.reject(target)
                    path.unlink()
                    path.hardlink_to(backup)
                    self.reject(target)
                    path.unlink()
                    if os.name != 'nt':
                        path.symlink_to(backup)
                        self.reject(target)
                        path.unlink()
                    backup.rename(path)
            extra = self.build / 'extra.EXE'
            extra.write_bytes(b'other')
            self.reject(target)
            extra.unlink()
            installer.unlink()

    def test_preserves_existing_output(self) -> None:
        self.output.write_bytes(b'existing')
        for target in TARGETS:
            installer = self.prepare(target)
            with self.assertRaises(FileExistsError):
                record(target, self.build, self.root)
            self.assertEqual(self.output.read_bytes(), b'existing')
            installer.unlink()

    def test_workflows_upload_only_expected_reports_after_checks(self) -> None:
        for job, check, target in [('windows-nsis', 'nsis_smoke.ps1', 'windows-x64'),
                                   ('macos-dmg', 'dmg.py', '${{ matrix.target }}')]:
            text = Path(f'.github/workflows/{job}.yml').read_text(encoding='utf-8')
            self.assertLess(text.index(check), text.index('package_evidence.py'))
            args = ('windows-x64 "$env:RUNNER_TEMP/NSIS build" "$env:RUNNER_TEMP"' if job == 'windows-nsis'
                    else '"${{ matrix.target }}" "$HOME/output" "$RUNNER_TEMP"')
            self.assertIn('python -IB tools/packaging/package_evidence.py ' + args + '\n', text)
            self.assertLess(text.index('package_evidence.py'), text.index('actions/upload-artifact'))
            self.assertNotIn('always()', text)
            wheel = ('      - uses: actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02\n'
                     '        with:\n          name: wheel-evidence-' + target + '-${{ github.run_attempt }}\n'
                     '          path: ${{ runner.temp }}/wheel-evidence.json\n'
                     '          retention-days: 3\n          if-no-files-found: error\n')
            self.assertEqual(text.count(wheel), 1)
            text = text.replace(wheel, '')
            step = next(block for block in text.split('\n      - ') if check in block)
            env = step.split('        env:\n', 1)[1].split('        run:', 1)[0].splitlines()
            self.assertIn('          DESKTOP_INVENTORY: ${{ runner.temp }}/inventory.json', env)
            self.assertIn("          DESKTOP_BASE_LIBRARY_EVIDENCE: '1'", env)
            self.assertIn("          DESKTOP_FREEZER_INPUT_EVIDENCE: '1'", env)
            self.assertEqual(text.count('DESKTOP_FREEZER_INPUT_EVIDENCE'), 1)
            reports = ['inventory', 'package-evidence', 'base-library-evidence', 'freezer-input-evidence']
            if job == 'macos-dmg':
                self.assertNotIn('WINDOWS_HELPER_INVENTORY', text)
                self.assertIn("          DESKTOP_MACOS_QT_INPUTS: '1'", env)
                reports.append('macos-qt-inputs')
            else:
                self.assertNotIn('DESKTOP_MACOS_QT_INPUTS', text)
                self.assertIn("          WINDOWS_HELPER_INVENTORY: '1'", env)
                self.assertEqual(text.count('WINDOWS_HELPER_INVENTORY'), 1)
                reports.append('windows-helper-inventory')
            self.assertEqual(text.count('actions/upload-artifact'), len(reports))
            for report in reports:
                self.assertIn('      - uses: actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02\n'
                              '        with:\n          name: ' + report + '-' + target + '-${{ github.run_attempt }}\n'
                              '          path: ${{ runner.temp }}/' + report + '.json\n'
                              '          retention-days: 3\n          if-no-files-found: error\n', text)
