import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ai_usage_tracker.version import VERSION
from tools.packaging import inventory, preflight


class WheelEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.root / 'pip-report.json'
        self.output = self.root / 'wheel-evidence.json'
        self.manifest = self.root / 'inventory.json'
        self.revision = inventory.revision()
        self.fixture('windows-x64')

    def fixture(self, target: str) -> None:
        self.target = target
        inputs = {'PyInstaller': '6.19.0', 'PySide6-Essentials': '6.10.2',
                  'shiboken6': '6.10.2', 'tzdata': '2025.3'}
        if target == 'windows-x64':
            inputs['pywin32'] = '311'
            platform = 'win_amd64'
        else:
            inputs.update({'pyobjc-' + key: '11.1' for key in
                           ('core', 'framework-Cocoa', 'framework-Security', 'framework-UserNotifications')})
            platform = 'macosx_11_0_universal2'
        tag = 'v' + VERSION
        self.manifest.write_bytes(json.dumps(dict(schema=1, target=target, revision=self.revision,
            tag=tag, intended_artifact=preflight.artifact_name(target, tag), entries=[{'path': 'private'}],
            build_inputs=inputs)).encode())
        rows = []
        for name, version in (inputs | {'packaging': '26.0'}).items():
            tags = 'py3-none-any' if name in ('tzdata', 'packaging') else 'cp39-abi3-' + platform
            filename = f'{name.replace("-", "_")}-{version}-{tags}.whl'
            digest = hashlib.sha256(filename.encode()).hexdigest()
            rows.append(dict(metadata=dict(name=name, version=version, description='private'),
                             download_info=dict(url='https://files.pythonhosted.org/private/' + filename,
                                                archive_info=dict(hashes=dict(sha256=digest)))))
        self.source.write_bytes(json.dumps(dict(version='1', install=rows, environment={'private': 1})).encode())

    def invoke(self, success: bool, attempt: str = '2') -> None:
        result = subprocess.run([sys.executable, '-IB', 'tools/packaging/wheel_evidence.py', self.target],
                                env=dict(os.environ, RUNNER_TEMP=str(self.root), GITHUB_RUN_ID='123',
                                         GITHUB_RUN_ATTEMPT=attempt), capture_output=True, text=True, timeout=15)
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.stderr, '' if success else 'Wheel evidence validation failed\n')
        self.assertEqual(result.returncode, 0 if success else 1)

    def test_only_sorted_downloads_and_join_keys(self) -> None:
        for target in preflight.TARGETS:
            self.fixture(target)
            self.invoke(True)
            raw = self.output.read_bytes()
            report = json.loads(raw)
            wheels = report.pop('pip_reported_wheels')
            self.assertEqual(report, dict(schema=1, target=target, revision=self.revision, run_id='123',
                run_attempt='2', inventory_sha256=hashlib.sha256(self.manifest.read_bytes()).hexdigest()))
            data = json.loads(self.source.read_bytes())
            self.assertEqual(wheels, sorted([dict(name=item['metadata']['name'].lower(),
                version=item['metadata']['version'], filename=item['download_info']['url'].split('/')[-1],
                sha256=item['download_info']['archive_info']['hashes']['sha256'])
                for item in data['install']], key=lambda w: w['name']))
            self.output.unlink()
            data['install'].reverse()
            self.source.write_bytes(json.dumps(data).encode())
            self.invoke(True)
            self.assertEqual(raw, self.output.read_bytes())
            self.output.unlink()

    def test_fail_closed_without_echoing_values(self) -> None:
        raw = self.source.read_bytes()
        rows = json.loads(raw)['install']
        for bad in (b'{private', raw.replace(b'"install":', b'"install": [], "install":'),
                    raw.replace(b'6.10.2', b'6.10.1'), raw.replace(b'win_amd64', b'win_arm64'),
                    raw.replace(b'cp39-abi3', b'cp39-cp312'), raw.replace(b'private/', b'../'),
                    raw.replace(b'"hashes":', b'"hash": "sha256=private", "hashes":'),
                    raw.replace(b'"metadata":', b'"is_direct": true, "metadata":'),
                    raw.replace(b'private/', b'%2fprivate/'), raw.replace(b'.whl', b'.zip'),
                    raw.replace(b'"sha256":', b'"md5":'), raw.replace(b'PyInstaller-', b'wrong-'),
                    json.dumps(dict(version='1', install=rows[1:])).encode(),
                    json.dumps(dict(version='1', install=rows + rows)).encode(), raw + b' ' * (8 << 20)):
            self.source.write_bytes(bad)
            self.invoke(False)
            self.assertFalse(self.output.exists())

    def test_identity_and_collision(self) -> None:
        self.invoke(False, 'private')
        self.manifest.write_bytes(self.manifest.read_bytes().replace(self.revision.encode(), b'0' * 40))
        self.invoke(False)
        self.fixture(self.target)
        self.output.write_bytes(b'prior')
        self.invoke(False)
        self.assertEqual(self.output.read_bytes(), b'prior')

    def test_linked_report_rejected(self) -> None:
        (self.root / 'alias').hardlink_to(self.source)
        self.invoke(False)
        self.assertFalse(self.output.exists())

    def test_only_packaging_pr_jobs_collect_after_checks(self) -> None:
        jobs = set()
        for path in Path('.github/workflows').glob('*.yml'):
            text = path.read_text(encoding='utf-8')
            if 'pip-report.json' not in text and 'wheel_evidence.py' not in text:
                continue
            jobs.add(path.stem)
            self.assertIn('on:\n  pull_request:', text)
            self.assertEqual(text.count('pip install'), 1)
            self.assertEqual(text.count('pip-report.json'), 1)
            self.assertIn('requirements-freeze.txt --report "$', text)
            self.assertLess(text.index('--report'), text.index('package_evidence.py'))
            self.assertLess(text.index('package_evidence.py'), text.index('wheel_evidence.py'))
            self.assertLess(text.index('wheel_evidence.py'), text.index('actions/upload-artifact'))
        self.assertEqual(jobs, {'windows-nsis', 'macos-dmg'})
