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

        def frozen(product: Path, mac: bool, *, smoke: bool) -> None:
            self.assertFalse(smoke)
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
        self.assertEqual(transaction.apply(self.root, self.link, '3.0.0'), [])
        self.assertEqual(transaction.apply(self.root, self.link, None), [])
        self.assertEqual(unrelated.read_bytes(), b'keep')
        self.assertFalse(self.link.exists())
        self.assertFalse((self.root / transaction.APP).exists())
        self.assertIsNone(self.entry)

    def test_deleted_shortcut_allows_upgrade_and_removal(self) -> None:
        transaction.apply(self.root, self.link, VERSION)
        self.link.unlink()
        self.assertFalse(transaction.apply(self.root, self.link, '3.0.0'))
        self.assertEqual(self.link.read_bytes(), b'shortcut')
        self.assertTrue(self.entry and self.entry['DisplayVersion'] == '3.0.0')
        self.link.unlink()
        self.assertFalse(transaction.apply(self.root, self.link, None))
        self.assertIsNone(self.entry)
        self.assertFalse(self.root.exists())
        self.assertFalse(self.link.exists())

    def test_foreign_shortcut_and_redirected_menu_are_preserved(self) -> None:
        transaction.apply(self.root, self.link, VERSION)
        before = self.entry
        self.link.write_bytes(b'foreign')
        alias = temporary_alias(self.root.parent)
        redirected = alias / self.link.name
        redirected.write_bytes(b'shortcut')
        for link in (self.link, redirected):
            for version in ('3.0.0', None):
                with self.assertRaises(OSError):
                    transaction.apply(self.root, link, version)
                self.assertEqual(self.entry, before)
                self.assertEqual(self.link.read_bytes(), b'foreign')
                self.assertEqual(redirected.read_bytes(), b'shortcut')

    def test_registration_failure_restores_missing_link_state(self) -> None:
        transaction.apply(self.root, self.link, VERSION)
        self.link.unlink()
        before = self.entry

        def fail_once(values: dict[str, str] | None) -> None:
            self.register(values)
            if values != before:
                raise PermissionError('registry locked')

        for version in ('3.0.0', None):
            with patch.object(transaction, 'register', fail_once), self.assertRaisesRegex(PermissionError, 'registry'):
                transaction.apply(self.root, self.link, version)
            self.assertEqual(self.entry, before)
            self.assertFalse(self.link.exists())
            self.assertEqual((self.root / transaction.APP).read_bytes(), b'original')
            self.assertFalse(list(self.root.parent.glob('.aut-*')))

    def check_cleanup(self, version: str | None, failure: str) -> None:
        transaction.apply(self.root, self.link, VERSION)
        keep = self.root / '_internal/keep.txt'
        keep.write_bytes(b'keep')
        app = self.root / transaction.APP
        (self.payload / transaction.APP).write_bytes(b'new')
        manifest = self.payload / transaction.MANIFEST
        manifest.write_text(manifest.read_text().replace(
            f'{transaction.digest(app)}\t{transaction.APP}',
            f'{transaction.digest(self.payload / transaction.APP)}\t{transaction.APP}'))
        backup = self.root.with_name('.aut-' + 'a' * 32)
        blocked = {'shortcut': backup.with_suffix('.lnk'), 'file': backup / transaction.REMOVE,
                   'directory': backup / '_internal'}[failure]
        method = 'rmdir' if failure == 'directory' else 'unlink'
        remove = getattr(Path, method)

        def deny(path: Path, missing_ok: bool = False) -> None:
            if path == blocked:
                raise PermissionError('locked')
            remove(path)

        with patch.object(transaction, 'uuid4') as identifier, patch.object(Path, method, deny):
            identifier.return_value.hex = 'a' * 32
            leftovers = transaction.apply(self.root, self.link, version)
        self.assertIn(blocked, leftovers)
        self.assertEqual(transaction.cleanup_status(self.root.parent, leftovers), 3)
        report, = self.root.parent.glob('AI Usage Tracker-cleanup-*.txt')
        self.assertIn(str(blocked), report.read_text(encoding='utf-8').splitlines())
        self.assertTrue(blocked.exists())
        self.assertFalse((backup / transaction.APP).exists())
        self.assertFalse((backup / '_internal/LICENSE').exists())
        self.assertEqual(keep.read_bytes(), b'keep')
        if version is None:
            self.assertIsNone(self.entry)
            self.assertFalse(app.exists())
            self.assertFalse(self.link.exists())
        else:
            self.assertTrue(self.entry and self.entry['DisplayVersion'] == version)
            self.assertEqual(app.read_bytes(), b'new')
            self.assertEqual(self.link.read_bytes(), b'shortcut')

    def test_upgrade_locked_shortcut(self) -> None:
        self.check_cleanup('3.0.0', 'shortcut')

    def test_warning_status_survives_unwritable_report(self) -> None:
        self.assertEqual(transaction.cleanup_status(self.root, [self.link]), 3)
        self.assertEqual(transaction.cleanup_status(self.root, []), 0)

    def test_upgrade_locked_backup_file(self) -> None:
        self.check_cleanup('3.0.0', 'file')

    def test_upgrade_locked_backup_directory(self) -> None:
        self.check_cleanup('3.0.0', 'directory')

    def test_removal_locked_shortcut(self) -> None:
        self.check_cleanup(None, 'shortcut')

    def test_removal_locked_backup_file(self) -> None:
        self.check_cleanup(None, 'file')

    def test_removal_locked_backup_directory(self) -> None:
        self.check_cleanup(None, 'directory')
