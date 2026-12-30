import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage_tracker.version import VERSION
from tools.packaging import nsis, nsis_apply as transaction


def temporary_alias(base: Path) -> Path:
    target = base / 'temporary'
    target.mkdir()
    alias = base / 'alias'
    if sys.platform == 'win32':
        subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', alias.name, target.name],
                       cwd=base, check=True, capture_output=True, timeout=10)
    else:
        alias.symlink_to(target, target_is_directory=True)
    return alias


class WindowsInstaller(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / 'new output'
        self.tag = 'v' + VERSION
        self.product = self.out / 'freeze/dist/AI Usage Tracker'

    def test_wrong_version_never_freezes(self) -> None:
        with patch.object(nsis.freeze, 'build') as freeze:
            for tag in ('v0.0.0', '../bad', self.tag + '\n'):
                with self.assertRaises(nsis.PreflightError):
                    nsis.build(tag, self.out)
            freeze.assert_not_called()
            self.assertFalse(self.out.exists())

    def test_existing_output_untouched(self) -> None:
        self.out.mkdir()
        with patch.object(nsis.freeze, 'checked_target'), self.assertRaises(FileExistsError):
            nsis.build(self.tag, self.out)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_inventory_hashes_nested_files_including_empty(self) -> None:
        self.product.mkdir(parents=True)
        (self.product / 'empty.dll').touch()
        self.assertEqual(nsis.inventory(self.product),
                         'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855\tempty.dll\n')

    def test_reject_link_or_reserved_name(self) -> None:
        self.product.mkdir(parents=True)
        entry = self.product / 'Uninstall.exe'
        entry.touch()
        with self.assertRaises(nsis.PreflightError):
            nsis.inventory(self.product)
        entry.unlink()
        target = self.root / 'target'
        target.touch()
        (self.product / 'alias').hardlink_to(target)
        with self.assertRaises(nsis.PreflightError):
            nsis.inventory(self.product)

    def test_failed_compiler_does_not_publish_partial_artifact(self) -> None:
        output = temporary_alias(self.root) / 'new output'

        def frozen(product: Path, mac: bool) -> None:
            self.assertEqual(product, output.resolve(strict=True) / 'freeze/dist' / nsis.freeze.NAME)
            self.assertFalse(mac)
            product.mkdir(parents=True)
            (product / 'app.exe').write_bytes(b'app')

        def fail(directory: Path, version: str) -> None:
            (directory / 'setup.exe').write_bytes(b'partial')
            raise subprocess.CalledProcessError(1, 'makensis')

        with (patch.object(nsis.freeze, 'checked_target'), patch.object(nsis.freeze, 'dependencies'),
              patch.object(nsis.freeze.subprocess, 'run'), patch.object(nsis.freeze, 'verify', frozen),
              patch.object(nsis, 'compile_setup', fail), self.assertRaises(subprocess.CalledProcessError)):
            nsis.build(self.tag, output)
        self.assertEqual((output / 'compiler/setup.exe').read_bytes(), b'partial')
        self.assertFalse(list(output.glob('*.exe')))

    def test_foreign_freeze_directory_never_reaches_compiler(self) -> None:
        with (patch.object(nsis.freeze, 'checked_target'), patch.object(nsis.freeze, 'build', return_value=self.root),
              patch.object(nsis, 'compile_setup') as compiler,
              self.assertRaisesRegex(nsis.PreflightError, 'Unexpected freeze directory')):
            nsis.build(self.tag, self.out)
        compiler.assert_not_called()


class SyntheticTransaction(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve(strict=True)
        self.root = base / 'destination'
        self.link = base / 'menu.lnk'
        self.payload = base / 'payload'
        (self.payload / '_internal').mkdir(parents=True)
        for name in (transaction.APP, '_internal/LICENSE', '_internal/NOTICE'):
            (self.payload / name).write_bytes(b'original')
        (self.payload / transaction.MANIFEST).write_text(nsis.inventory(self.payload), encoding='utf-8')
        (self.payload / transaction.REMOVE).write_bytes(b'remove')
        (base / 'app.lnk').write_bytes(b'shortcut')
        self.entry: dict[str, str] | None = None
        self.enterContext(patch.object(transaction.sys, 'executable', str(base / 'helper.exe')))
        self.enterContext(patch.object(transaction, 'registration', lambda: self.entry))
        self.enterContext(patch.object(transaction, 'register', self.register))

    def register(self, value: dict[str, str] | None) -> None:
        self.entry = value

    def test_foreign_directory(self) -> None:
        self.root.mkdir()
        with self.assertRaises(OSError):
            transaction.apply(self.root, self.link, VERSION)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_redirected_install_parent_is_refused(self) -> None:
        alias = temporary_alias(self.root.parent)
        with self.assertRaisesRegex(OSError, 'Redirected installation path'):
            transaction.apply(alias / 'destination', self.link, VERSION)
        self.assertEqual(list(alias.resolve(strict=True).iterdir()), [])
        self.assertFalse(self.link.exists())
        self.assertIsNone(self.entry)

    def test_partial_write_restores_old_files(self) -> None:
        transaction.apply(self.root, self.link, VERSION)
        with patch.object(transaction.shutil, 'copyfileobj', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                transaction.apply(self.root, self.link, '3.0.0')
        self.assertEqual((self.root / transaction.APP).read_bytes(), b'original')
        self.assertEqual(self.link.read_bytes(), b'shortcut')
        self.assertTrue(self.entry and self.entry['DisplayVersion'] == VERSION)

    def test_modified_payload_refuses_removal(self) -> None:
        transaction.apply(self.root, self.link, VERSION)
        app = self.root / transaction.APP
        app.write_bytes(b'changed')
        with self.assertRaises(OSError):
            transaction.apply(self.root, self.link, None)
        self.assertEqual(app.read_bytes(), b'changed')

    def test_upgrade_then_remove_preserves_unowned_files(self) -> None:
        transaction.apply(self.root, self.link, VERSION)
        unrelated = self.root / '_internal/keep.txt'
        unrelated.write_bytes(b'keep')
        transaction.apply(self.root, self.link, '3.0.0')
        transaction.apply(self.root, self.link, None)
        self.assertEqual(unrelated.read_bytes(), b'keep')
        self.assertFalse(self.link.exists())
        self.assertFalse((self.root / transaction.APP).exists())
        self.assertIsNone(self.entry)
