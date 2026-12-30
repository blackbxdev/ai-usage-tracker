import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage_tracker.version import VERSION
from tools.packaging import dmg, freeze
from tools.packaging.preflight import PreflightError


class DmgTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.output = self.root / 'new output'
        self.tag = 'v' + VERSION
        self.target = 'macos-arm64'
        self.enterContext(patch.object(freeze, 'native_target', return_value=self.target))
        self.freeze = self.enterContext(patch.object(freeze, 'build'))

    def test_bad_inputs_never_freeze(self) -> None:
        for target, tag in [('windows-x64', self.tag), ('macos-x64', self.tag),
                            (self.target, '../bad'), (self.target, 'v99.99.99')]:
            with self.subTest(target=target, tag=tag), self.assertRaises(PreflightError):
                dmg.build(target, tag, self.output)
        self.freeze.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_existing_output_untouched(self) -> None:
        self.output.mkdir()
        with self.assertRaises(FileExistsError):
            dmg.build(self.target, self.tag, self.output)
        self.freeze.assert_not_called()

    def test_applications_parent_rejected(self) -> None:
        parent = self.root / 'Applications'
        parent.mkdir()
        with self.assertRaises(PreflightError):
            dmg.build(self.target, self.tag, parent / 'output')
        self.freeze.assert_not_called()

    def test_missing_image_leaves_no_output(self) -> None:
        with patch.object(dmg, '_package'), self.assertRaises(FileNotFoundError):
            dmg.build(self.target, self.tag, self.output)
        self.assertFalse(self.output.exists())

    def test_failed_verification_discards_partial_image(self) -> None:
        def fail(image: Path, app: Path, arch: str) -> None:
            image.write_bytes(b'partial')
            raise PreflightError('invalid image')

        with patch.object(dmg, '_package', side_effect=fail), self.assertRaisesRegex(PreflightError, 'invalid image'):
            dmg.build(self.target, self.tag, self.output)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_normal_freeze_and_preflight_name(self) -> None:
        def package(image: Path, app: Path, arch: str) -> None:
            self.assertEqual(arch, 'arm64')
            image.write_bytes(b'verified')

        with patch.object(dmg, '_package', side_effect=package):
            result = dmg.build(self.target, self.tag, self.output)
        self.freeze.assert_called_once_with(self.target, self.tag, self.freeze.call_args.args[2])
        self.assertEqual(result, self.output / f'ai-usage-tracker-{self.tag}-macos-arm64.dmg')
        self.assertEqual(result.read_bytes(), b'verified')

    def test_detach_after_mount_check_failure(self) -> None:
        with patch.object(dmg, '_hdiutil') as run, patch.object(Path, 'is_mount', return_value=False):
            with self.assertRaises(PreflightError), dmg._mounted(self.root / 'image.dmg'):
                self.fail('unmounted directory accepted')
        attach, detach = run.call_args_list
        self.assertIn('-readonly', attach.args)
        self.assertEqual(detach.args, ('detach', attach.args[attach.args.index('-mountpoint') + 1]))

    def test_detach_even_after_partial_attach(self) -> None:
        with patch.object(dmg, '_hdiutil', side_effect=[subprocess.TimeoutExpired('attach', 60), None]) as run:
            with patch.object(Path, 'is_mount', return_value=True), self.assertRaises(subprocess.TimeoutExpired):
                with dmg._mounted(self.root / 'image.dmg'):
                    self.fail('timed out')
        self.assertEqual(run.call_args.args[0], 'detach')

    def test_changed_bytes_detected_even_at_same_size(self) -> None:
        file = self.root / 'data'
        file.write_bytes(b'one')
        original = dmg._manifest(self.root)
        file.write_bytes(b'two')
        self.assertNotEqual(original, dmg._manifest(self.root))

    def test_escaping_link_rejected(self) -> None:
        app = self.root / 'bundle'
        app.mkdir()
        link = app / 'external'
        link.symlink_to('..', target_is_directory=True)
        with self.assertRaises(PreflightError):
            dmg._manifest(app)

    def test_mismatched_plugin_rejected(self) -> None:
        with patch.object(subprocess, 'check_output', side_effect=[b'x86_64', b'arm64']):
            with self.assertRaisesRegex(PreflightError, 'libqcocoa'):
                dmg._architecture(self.root, 'x86_64')
