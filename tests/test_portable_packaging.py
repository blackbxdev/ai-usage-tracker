import base64
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.packaging import notices
from tools.packaging.preflight import PreflightError, artifact_name, preflight


class PackagingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.notices = self.root / 'licenses/desktop'
        shutil.copytree(Path(__file__).resolve().parents[1] / 'licenses/desktop', self.notices)
        self.files = {
            'ai_usage_tracker/version.py': b"VERSION = '3.0.0'\n",
            'ai_usage_tracker/qtapp/__main__.py': b'raise AssertionError',
            'ai_usage_tracker/windows/__init__.py': b'raise AssertionError',
            'requirements-qt.txt': b'PySide6-Essentials==6.10.2',
            'requirements-windows.txt': b'pywin32==311',
            'LICENSE': b'Sample license', 'NOTICE': b'Sample notice',
        }
        for icon in ('ai-usage-tracker', 'providers/balance', 'providers/quota', 'providers/claude'):
            self.files[f'assets/{icon}.png'] = base64.b64decode(
                'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk'
                '+A8AAQUBAScY42YAAAAASUVORK5CYII=')
        for name, data in self.files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def cli(self, target: str, tag: str) -> subprocess.CompletedProcess[str]:
        script = Path(__file__).resolve().parents[1] / 'tools/packaging/preflight.py'
        return subprocess.run([sys.executable, '-IBS', str(script), target, tag, '--root', str(self.root)],
                              cwd=self.root, capture_output=True, text=True, timeout=10)

    def test_notice_points_to_packaged_index(self) -> None:
        notice = (Path(__file__).resolve().parents[1] / 'NOTICE').read_text(encoding='utf-8')
        pointers = [word for word in notice.split() if word.endswith('/INDEX.txt')]
        self.assertEqual(pointers, ['licenses/desktop/INDEX.txt'])
        broken = notice.replace(pointers[0], 'licenses/INDEX.txt')
        for mac in (False, True):
            with self.subTest(mac=mac):
                indexes = {path.as_posix() for path in notices.files(mac) if path.name == 'INDEX.txt'}
                self.assertEqual(indexes.intersection(notice.split()), set(pointers))
                self.assertFalse(indexes.intersection(broken.split()))

    def test_notice_integrity(self) -> None:
        for name in ('INDEX.txt', 'LGPL-3.0-only.txt', 'GPL-3.0-only.txt', 'Python.txt',
                     'PyInstaller.txt', 'tzdata.txt', 'Apache-2.0.txt', 'pywin32.txt'):
            with self.subTest(name=name):
                path = self.notices / name
                original = path.read_bytes().replace(b'\r\n', b'\n')
                path.unlink()
                with self.assertRaisesRegex(PreflightError, name):
                    preflight(self.root, 'windows-x64', 'v3.0.0')
                path.write_bytes((self.notices / 'pyobjc-core.txt').read_bytes())
                with self.assertRaisesRegex(PreflightError, name):
                    preflight(self.root, 'windows-x64', 'v3.0.0')
                path.write_bytes(original.replace(b'\n', b'\r\n'))
                preflight(self.root, 'windows-x64', 'v3.0.0')

    def test_redirected_notices(self) -> None:
        if sys.platform == 'win32':
            self.notices.rename(self.root / 'other')
            subprocess.run(['cmd', '/c', 'mklink', '/J', self.notices, self.root / 'other'], check=True)
        else:
            self.notices.symlink_to(self.notices.rename(self.root / 'other'), target_is_directory=True)
        with self.assertRaisesRegex(PreflightError, 'desktop'):
            preflight(self.root, 'windows-x64', 'v3.0.0')

    def test_stable_and_beta_names(self) -> None:
        for tag in ('v3.0.0', 'v3.0.0-beta.12'):
            for target, suffix in (('windows-x64', 'exe'), ('macos-arm64', 'dmg'), ('macos-x64', 'dmg')):
                self.assertEqual(artifact_name(target, tag), f'ai-usage-tracker-{tag}-{target}.{suffix}')

    def test_invalid_tags(self) -> None:
        for tag in ('3.0.0', 'v03.0.0', 'v3.0.0-beta.0', 'v3.0.0-rc.1', 'v3.0.0/extra'):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                artifact_name('windows-x64', tag)

    def test_each_input_required(self) -> None:
        for name, data in self.files.items():
            with self.subTest(name=name):
                path = self.root / name
                path.unlink()
                with self.assertRaises(ValueError) as error:
                    preflight(self.root, 'windows-x64', 'v3.0.0')
                self.assertIn(name, str(error.exception))
                path.write_bytes(data)

    def test_invalid_inputs(self) -> None:
        for name, data in [('NOTICE', b''), ('assets/providers/quota.png', b'not PNG'),
                           ('requirements-windows.txt', b'pyobjc-core==11.1'),
                           ('ai_usage_tracker/version.py', b'raise AssertionError')]:
            with self.subTest(name=name):
                (self.root / name).write_bytes(data)
                with self.assertRaises(ValueError) as error:
                    preflight(self.root, 'windows-x64', 'v3.0.0')
                self.assertIn(name, str(error.exception))
                (self.root / name).write_bytes(self.files[name])

    def test_macos_beta(self) -> None:
        (self.root / 'ai_usage_tracker/version.py').write_bytes(b"VERSION = '3.0.0-beta.1'\n")
        shell = self.root / 'ai_usage_tracker/macos'
        shell.mkdir()
        (shell / '__init__.py').write_bytes(b'raise AssertionError')
        (self.root / 'requirements-macos.txt').write_bytes(b'pyobjc-framework-Cocoa==11.1')
        for target in ('macos-arm64', 'macos-x64'):
            self.assertEqual(preflight(self.root, target, 'v3.0.0-beta.1'),
                             f'ai-usage-tracker-v3.0.0-beta.1-{target}.dmg')
            for name in ('pyobjc-core', 'pyobjc-framework-Cocoa', 'pyobjc-framework-Security',
                         'pyobjc-framework-UserNotifications'):
                path = self.notices / (name + '.txt')
                original = path.read_bytes()
                path.write_bytes((self.notices / 'pywin32.txt').read_bytes())
                with self.assertRaisesRegex(PreflightError, name):
                    preflight(self.root, target, 'v3.0.0-beta.1')
                path.write_bytes(original)

    def test_invalid_manifests_fail_api_and_cli(self) -> None:
        shell = self.root / 'ai_usage_tracker/macos'
        shell.mkdir()
        (shell / '__init__.py').write_bytes(b'raise AssertionError')
        windows = 'requirements-windows.txt'
        qt = 'requirements-qt.txt'
        cases = (
            ('windows-x64', windows, 'pywin32==...'),
            ('windows-x64', windows, 'pywin32==3..1'),
            ('windows-x64', windows, 'pywin32==311 garbage'),
            ('windows-x64', qt, 'PySide6-Essentials==.'),
            ('windows-x64', windows, 'pywin32==311; sys_platform == "darwin"'),
            ('macos-arm64', 'requirements-macos.txt', 'pyobjc-framework-Cocoa==11.1 ; sys_platform == "win32"'),
            ('macos-x64', qt, 'PySide6-Essentials==6.10.2; sys_platform == "win32"'),
            ('windows-x64', windows, 'pywin32==311; sys_platform == "win32" or True'),
            ('windows-x64', windows, 'pywin32==311; python_version >= "3.12"'),
            ('windows-x64', windows, 'pywin32==311\nother>=1'),
        )
        for target, name, text in cases:
            path = self.root / name
            path.write_text(text, encoding='utf-8')
            with self.subTest(api=text):
                with self.assertRaises(PreflightError) as error:
                    preflight(self.root, target, 'v3.0.0')
                self.assertIn(name, str(error.exception))
            with self.subTest(cli=text):
                result = self.cli(target, 'v3.0.0')
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, '')
                self.assertIn(name, result.stderr)
            path.write_bytes(self.files.get(name, b'pyobjc-framework-Cocoa==11.1'))

    def test_target_markers_for_stable_and_beta(self) -> None:
        shell = self.root / 'ai_usage_tracker/macos'
        shell.mkdir()
        (shell / '__init__.py').write_bytes(b'raise AssertionError')
        (self.root / 'requirements-qt.txt').write_bytes(
            b'# Shared\nPySide6-Essentials==6.10.2\nshiboken6==6.10.2\ntzdata==2025.3\n')
        (self.root / 'requirements-windows.txt').write_bytes(
            b"PySide6==6.10.2; sys_platform == 'win32'\npywin32==311; sys_platform == 'win32'\n")
        (self.root / 'requirements-macos.txt').write_bytes(
            b"pyobjc-core==11.1 ; sys_platform == 'darwin'\n"
            b"pyobjc-framework-Cocoa==11.1 ; sys_platform == 'darwin'\n"
            b"pyobjc-framework-Security==11.1 ; sys_platform == 'darwin'\n"
            b"pyobjc-framework-UserNotifications==11.1 ; sys_platform == 'darwin'\n")
        for tag in ('v3.0.0', 'v3.0.0-beta.2'):
            (self.root / 'ai_usage_tracker/version.py').write_bytes(f"VERSION = '{tag[1:]}'\n".encode())
            for target in ('windows-x64', 'macos-arm64', 'macos-x64'):
                with self.subTest(tag=tag, target=target):
                    expected = artifact_name(target, tag)
                    self.assertEqual(preflight(self.root, target, tag), expected)
                    result = self.cli(target, tag)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), expected)

    def test_cli_success_without_site_packages(self) -> None:
        result = self.cli('windows-x64', 'v3.0.0')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'ai-usage-tracker-v3.0.0-windows-x64.exe')

    def test_cli_reports_both_missing_native_inputs(self) -> None:
        result = self.cli('macos-arm64', 'v3.0.0')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn('ai_usage_tracker/macos/__init__.py', result.stderr)
        self.assertIn('requirements-macos.txt', result.stderr)

    def test_cli_rejects_unsupported_target_and_version_errors(self) -> None:
        for target, tag, reason in [('windows-arm64', 'v3.0.0', 'target'),
                                    ('windows-x64', 'v3.0.0-beta.1', 'version.py'),
                                    ('windows-x64', 'v3.0', 'tag')]:
            with self.subTest(target=target, tag=tag):
                result = self.cli(target, tag)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, '')
                self.assertIn(reason, result.stderr)
                self.assertNotIn('Traceback', result.stderr)
