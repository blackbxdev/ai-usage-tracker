import base64
import hashlib
import json
import os
import tempfile
import unittest
from importlib import metadata
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from tools.packaging import dmg, freeze, inventory
from tools.packaging.preflight import PreflightError


class InventoryTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.app = self.base / 'app'
        self.app.mkdir()
        self.report = self.base / 'review.json'
        self.plugin = self.app / '_internal/PySide6/plugins/platforms/qwindows.dll'
        self.plugin.parent.mkdir(parents=True)
        self.plugin.write_bytes(b'plugin')
        (self.app / '_internal/NOTICE').write_bytes(b'not for export')
        info = self.base / 'installed/fixture.dist-info'
        info.mkdir(parents=True)
        (info / 'METADATA').write_text('Name: fixture\nVersion: 1.2\n', encoding='ascii')
        digest = base64.urlsafe_b64encode(hashlib.sha256(b'plugin').digest()).decode().rstrip('=')
        (info / 'RECORD').write_text(f'PySide6/plugins/platforms/qwindows.dll,sha256={digest},6\n', encoding='ascii')
        installed = self.base / 'installed/PySide6/plugins/platforms/qwindows.dll'
        installed.parent.mkdir(parents=True)
        installed.write_bytes(b'plugin')
        self.enterContext(patch.object(metadata, 'distribution', return_value=metadata.Distribution.at(info)))
        self.enterContext(patch.dict(os.environ, {'DESKTOP_INVENTORY': str(self.report)}))
        self.enterContext(patch.object(inventory, 'revision', return_value='a' * 40))

    def emit(self) -> bytes:
        inventory.capture(self.app, 'windows-x64', 'v3.0.0')
        return self.report.read_bytes()

    def test_normal_payload(self) -> None:
        first = self.emit()
        self.assertNotIn(b'not for export', first)
        self.assertNotIn(self.base.name.encode(), first)
        data = json.loads(first)
        self.assertEqual(data['revision'], 'a' * 40)
        notice, plugin = data['entries']
        self.assertIn('notice', notice['roles'])
        self.assertEqual(notice['match'], 'unresolved')
        self.assertIn('qt-plugin', plugin['roles'])
        self.assertEqual(plugin['size'], 6)
        self.assertEqual(plugin['match'], 'verified-record-sha256')
        self.assertEqual(plugin['sha256'], hashlib.sha256(b'plugin').hexdigest())
        self.report.unlink()
        self.assertEqual(self.emit(), first)
        self.report.unlink()
        self.plugin.write_bytes(b'edited')
        changed = json.loads(self.emit())['entries'][1]
        self.assertNotEqual(changed['sha256'], plugin['sha256'])
        self.assertEqual(changed['match'], 'inferred-path')

    def test_links(self) -> None:
        if os.name == 'nt':
            for target in ('missing', '../app', '/external', 'bad', '.', 'C:/outside'):
                with self.subTest(target=target), self.assertRaises(PreflightError):
                    inventory.validate_links({PurePosixPath('bad'): target}, {PurePosixPath('.')}, set())
            return
        framework = self.app / 'Contents/Frameworks/QtCore.framework'
        versions = framework / 'Versions'
        (versions / 'A').mkdir(parents=True)
        (versions / 'A/QtCore').write_bytes(b'core')
        (versions / 'Current').symlink_to('A')
        (framework / 'QtCore').symlink_to('Versions/Current/QtCore')
        entries = inventory.scan(self.app, mac=True)
        self.assertEqual(entries[0].get('target'), 'Versions/Current/QtCore')
        self.assertIn('qt-module', entries[1]['roles'])
        self.assertEqual(len(entries), 5)
        with self.assertRaises(PreflightError):
            inventory.scan(self.app, mac=False)
        for target in ('missing', '../app', str(self.plugin), 'bad', '.', '_internal/NOTICE/foo'):
            link = self.app / 'bad'
            link.symlink_to(target)
            with self.subTest(target=target), self.assertRaises(PreflightError):
                inventory.scan(self.app, mac=True)
            link.unlink()

    def test_opt_in_only(self) -> None:
        del os.environ['DESKTOP_INVENTORY']
        inventory.capture(self.base / 'absent', 'windows-x64', 'v3.0.0')
        self.assertFalse(self.report.exists())

    def test_empty_and_hardlinked(self) -> None:
        empty = self.base / 'empty'
        empty.mkdir()
        with self.assertRaises(PreflightError):
            inventory.scan(empty, mac=True)
        os.link(self.plugin, self.base / 'alias')
        with self.assertRaises(PreflightError):
            self.emit()
        self.assertFalse(self.report.exists())

    def test_fail_closed(self) -> None:
        for target, tag in [('linux', 'v3.0.0'), ('windows-x64', '../bad')]:
            with self.assertRaises(PreflightError):
                inventory.capture(self.app, target, tag)
        with patch.object(Path, 'iterdir', side_effect=OSError), self.assertRaises(OSError):
            self.emit()
        self.assertFalse(self.report.exists())
        with patch.dict(os.environ, DESKTOP_INVENTORY=str(self.app / 'out.json')), self.assertRaises(PreflightError):
            self.emit()
        self.report.write_bytes(b'keep')
        with self.assertRaises(FileExistsError):
            self.emit()
        self.assertEqual(self.report.read_bytes(), b'keep')

    def test_dmg_output_collision_and_retry(self) -> None:
        target = 'macos-arm64'
        tag = 'v' + dmg.VERSION
        self.enterContext(patch.object(freeze, 'native_target', return_value=target))
        self.enterContext(patch.object(freeze, 'build', return_value=self.app))
        package = self.enterContext(patch.object(
            dmg, '_package', side_effect=lambda image, app, arch: image.write_bytes(b'dmg')))
        outputs = [self.report, self.base / 'REVIEW.JSON', self.app / '..' / 'review.json']
        if os.name != 'nt':
            alias = self.base / 'alias'
            alias.symlink_to(self.base, target_is_directory=True)
            outputs.append(alias / 'review.json')
        before = set(self.base.iterdir())
        for output in outputs:
            with self.subTest(output=output):
                with self.assertRaises(PreflightError):
                    dmg.build(target, tag, output)
                self.assertEqual(set(self.base.iterdir()), before)

        corrected = self.base / 'inventory.json'
        os.environ['DESKTOP_INVENTORY'] = str(corrected)

        def detached(copy: Path, platform: str, version: str) -> None:
            staged = package.call_args.args[0]
            self.assertEqual(staged.read_bytes(), b'dmg')
            self.assertEqual((copy, platform, version), (staged.parent / dmg.APP, target, tag))
            self.assertFalse(self.report.exists())

        with patch.object(dmg.installed, 'verify', side_effect=detached) as verify:
            image = dmg.build(target, tag, self.report)
        verify.assert_called_once()
        self.assertEqual(image.read_bytes(), b'dmg')
        self.assertEqual(json.loads(corrected.read_bytes())['target'], target)
        self.assertEqual(set(self.base.iterdir()), before | {self.report, corrected})

    def test_workflows(self) -> None:
        for job, build in [('windows-nsis', 'nsis_smoke.ps1'), ('macos-dmg', 'dmg.py')]:
            text = (freeze.ROOT / f'.github/workflows/{job}.yml').read_text(encoding='utf-8')
            self.assertIn(build, text)
            self.assertRegex(text, r'actions/upload-artifact@[a-f0-9]{40}\n')
            self.assertIn('retention-days: 3', text)
            self.assertIn('if-no-files-found: error', text)
            for key in ('DESKTOP_INVENTORY', 'path'):
                self.assertIn(key + ': ${{ runner.temp }}/inventory.json\n', text)
