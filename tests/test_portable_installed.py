import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.packaging import freeze, installed, inventory, notices, nsis
from tools.packaging.preflight import PreflightError


class DeliveredTests(unittest.TestCase):
    def setUp(self) -> None:
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app = base / 'app'
        self.report = base / 'inventory.json'
        self.enterContext(patch.dict(os.environ, DESKTOP_INVENTORY=str(self.report)))
        self.enterContext(patch.object(inventory, 'revision', return_value='1' * 40))
        self.enterContext(patch.object(inventory, 'provenance', return_value={}))
        self.target = 'windows-x64'
        self.tag = 'v3.0.0'
        self.remove = self.app / 'Uninstall.exe'
        self.keep = self.app / '_internal/keep.txt'

    def prepare(self) -> None:
        mac = self.target.startswith('macos-')
        data = self.app / ('Contents/Resources' if mac else '_internal')
        directory = data / notices.DIRECTORY
        directory.mkdir(parents=True)
        for name in notices.SHARED | (notices.MAC if mac else notices.WINDOWS):
            (directory / name).write_bytes((freeze.ROOT / notices.DIRECTORY / name).read_bytes())
        for name in ('LICENSE', 'NOTICE'):
            (data / name).write_bytes(b'text')
        self.binary = self.app / ('Contents/MacOS/' + freeze.NAME if mac else freeze.NAME + '.exe')
        self.binary.parent.mkdir(exist_ok=True)
        self.binary.write_bytes(b'app')

    def capture(self) -> None:
        inventory.capture(self.app, self.target, self.tag)
        if self.target == 'windows-x64':
            (self.app / 'files.sha256').write_bytes(nsis.inventory(self.app).encode())
            self.remove.write_bytes(b'uninstaller')

    def check_tree(self, keep: bool = False) -> None:
        installed.verify(self.app, self.target, self.tag, keep=keep)

    def test_manifest_must_match(self) -> None:
        self.prepare()
        self.capture()
        (self.app / 'files.sha256').write_bytes(b'invalid')
        with self.assertRaises(PreflightError):
            self.check_tree()

    def test_exact_payload(self) -> None:
        self.prepare()
        self.capture()
        self.check_tree()
        for change in (b'bad', b'longer', None):
            if change is None:
                self.binary.unlink()
            else:
                self.binary.write_bytes(change)
            rows = inventory.scan(self.app, mac=False)
            manifest = sorted(f"{row.get('sha256')}\t{row['path']}\n" for row in rows
                              if row['path'] not in ('Uninstall.exe', 'files.sha256'))
            (self.app / 'files.sha256').write_bytes(''.join(manifest).encode())
            with self.assertRaises(PreflightError):
                self.check_tree()

    def test_windows_exceptions(self) -> None:
        self.prepare()
        self.capture()
        with self.assertRaises(PreflightError):
            self.check_tree(True)
        self.keep.write_bytes(b'unrelated')
        with self.assertRaises(PreflightError):
            self.check_tree()
        self.check_tree(True)
        extra = self.app / 'keep.txt'
        extra.write_bytes(b'unrelated')
        with self.assertRaises(PreflightError):
            self.check_tree(True)
        extra.unlink()
        self.keep.write_bytes(b'changed')
        with self.assertRaises(PreflightError):
            self.check_tree(True)
        self.keep.unlink()
        self.remove.unlink()
        with self.assertRaises(PreflightError):
            self.check_tree()

    def test_wrong_build_or_entries(self) -> None:
        self.prepare()
        self.capture()
        report = json.loads(self.report.read_bytes())
        for key in ('target', 'tag', 'revision', 'intended_artifact', 'schema', 'entries'):
            with self.subTest(key=key), self.assertRaises(PreflightError):
                changed = json.dumps(report | {key: 'incorrect'}, sort_keys=True, indent=2)
                self.report.write_bytes((changed + '\n').encode())
                self.check_tree()
        self.report.unlink()
        with self.assertRaises(PreflightError):
            self.check_tree()

    def test_bad_index_even_when_inventoried(self) -> None:
        self.prepare()
        (self.keep.parent / notices.DIRECTORY / 'INDEX.txt').write_bytes(b'bad')
        self.capture()
        with self.assertRaises(PreflightError):
            self.check_tree()

    def test_mac_link_redirect(self) -> None:
        if os.name == 'nt':
            self.target = 'macos-x64'
            self.prepare()
            self.capture()
            self.check_tree()
            return
        self.target = 'macos-arm64'
        self.prepare()
        link = self.app / 'alias'
        link.symlink_to('Contents/Resources/LICENSE')
        self.capture()
        self.check_tree()
        link.unlink()
        link.symlink_to('Contents/Resources/NOTICE')
        with self.assertRaises(PreflightError):
            self.check_tree()
