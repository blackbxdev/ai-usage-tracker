import hashlib
import plistlib
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ai_usage_tracker.version import VERSION
from tools.packaging import freeze, notices

TAG = 'v' + VERSION
NAME = 'AI Usage Tracker'


class RendererTests(unittest.TestCase):
    def test_windows_notice(self) -> None:
        name = notices.DIRECTORY / 'llvmpipe.txt'
        self.assertIn(name, notices.files(False))
        self.assertNotIn(name, notices.files(True))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = root / '_internal'
        (data / notices.DIRECTORY).mkdir(parents=True)
        for item in notices.files(False):
            text = (freeze.ROOT / item).read_text(encoding='utf-8')
            (data / item).write_text(text, encoding='utf-8', newline='\r\n')
        self.assertIsNone(notices.problem(root, False, frozen=True))
        (data / name).write_bytes(b'changed')
        self.assertIn(name.name, notices.problem(root, False, frozen=True) or '')
        (data / name).unlink()
        self.assertIn(name.name, notices.problem(root, False, frozen=True) or '')

    def test_renderer_drift(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        dll = root / '_internal/PySide6/opengl32sw.dll'
        dll.parent.mkdir(parents=True)
        with patch.object(freeze, 'RENDERER_SIZE', 3), patch.object(
                freeze, 'RENDERER_SHA256', hashlib.sha256(b'abc').hexdigest()):
            dll.write_bytes(b'abc')
            freeze.verify_renderer(root)
            for content in (b'abd', b'ab', None):
                if content is None:
                    dll.rename(root / dll.name)
                else:
                    dll.write_bytes(content)
                with self.subTest(content=content), self.assertRaisesRegex(ValueError, dll.name):
                    freeze.verify_renderer(root)


class InputTests(unittest.TestCase):
    def test_wrong_pin(self) -> None:
        with patch.object(freeze.metadata, 'version', return_value='0'), self.assertRaisesRegex(
                ValueError, 'PyInstaller==6.19.0'):
            freeze.dependencies()

    def test_windows_arm_rejected(self) -> None:
        with patch.object(sys, 'platform', 'win32'), patch.object(freeze.platform, 'machine', return_value='ARM64'):
            with self.assertRaises(ValueError):
                freeze.native_target()

    def test_rosetta_rejected(self) -> None:
        with (patch.object(sys, 'platform', 'darwin'), patch.object(freeze.platform, 'machine', return_value='x86_64'),
              patch.object(subprocess, 'check_output', return_value=b'1\n'), self.assertRaisesRegex(ValueError, 'Rosetta')):
            freeze.native_target()

    def test_spec(self) -> None:
        for target, arch in [('windows-x64', None), ('macos-arm64', 'arm64'), ('macos-x64', 'x86_64')]:
            api = Mock()
            graph = api.Analysis.return_value
            modules = ['ai_usage_tracker.' + name for name in (
                'qtapp', 'qtapp.__main__', 'qtapp.host', 'qtapp.dialog', 'qtapp.forms', 'qtapp.preview',
                'qtapp.preferences', 'portable', 'config', 'scheduler', 'windows', 'windows.services',
                'windows.tray', 'macos', 'macos.services', 'macos.appkit', 'macos.login', 'macos.icons')]
            modules.extend(['objc', 'Foundation', 'AppKit', 'Security', 'UserNotifications', 'tzdata'])
            graph.pure = [(name, 'fixture.py', 'PYMODULE') for name in modules]
            suffixes = (['.cpython-312-darwin.so', '.abi3.so', '.so'] if arch else
                        ['.cp312-win_amd64.pyd', '.pyd'])
            graph.binaries = [(f'PySide6/{name}{suffixes[index]}', 'fixture', 'EXTENSION')
                              for index, name in zip((0, 1, -1), ('QtCore', 'QtGui', 'QtWidgets'))]
            graph.binaries.append(('win32cred.pyd', 'fixture', 'EXTENSION'))
            hooks = Mock()
            hooks.collect_data_files.return_value = []
            hooks.collect_submodules.return_value = ['tzdata']
            with (self.subTest(target=target), patch.object(sys, 'path', sys.path.copy()),
                  patch('importlib.machinery.EXTENSION_SUFFIXES', suffixes),
                  patch.object(sys, 'argv', ['desktop.spec', target, TAG]),
                  patch.dict(sys.modules, {'PyInstaller.utils.hooks': hooks}),
                  patch.object(freeze, 'native_target', return_value=target)):
                scope = {
                    'SPECPATH': str(freeze.TOOLS), 'Analysis': api.Analysis, 'EXE': api.EXE,
                    'COLLECT': api.COLLECT, 'PYZ': api.PYZ, 'BUNDLE': api.BUNDLE}
                spec = str(freeze.TOOLS / 'desktop.spec')
                runpy.run_path(spec, init_globals=scope)
                self.assertFalse(api.EXE.call_args.kwargs['console'])
                self.assertEqual(api.EXE.call_args.kwargs['target_arch'], arch)
                self.assertTrue(api.EXE.call_args.kwargs['exclude_binaries'])
                api.COLLECT.assert_called_once()
                analysis = api.Analysis.call_args.kwargs
                expected = {(str(freeze.ROOT / name), str(name.parent)) for name in notices.files(bool(arch))}
                self.assertEqual({row for row in analysis['datas'] if Path(row[1]) == notices.DIRECTORY}, expected)
                with patch.object(sys, 'argv', ['desktop.spec', target, TAG, '--smoke']):
                    runpy.run_path(spec, init_globals=scope)
                    self.assertEqual(api.Analysis.call_args.kwargs['datas'], analysis['datas'])
                self.assertIn('ai_usage_tracker.' + target.partition('-')[0], analysis['hiddenimports'])
                self.assertIn('gi', analysis['excludes'])
                self.assertIn('ai_usage_tracker.windows' if arch else 'ai_usage_tracker.macos', analysis['excludes'])
                self.assertEqual(api.BUNDLE.called, bool(arch))
                if arch:
                    self.assertTrue(api.BUNDLE.call_args.kwargs['info_plist']['LSUIElement'])
                    self.assertEqual(api.BUNDLE.call_args.kwargs['version'], VERSION.partition('-')[0])
                    for suffix in ('.cpython-311-darwin.so', '.pyd', '.abi3.so.bak'):
                        with self.subTest(suffix=suffix), patch.object(graph, 'binaries', [
                                *graph.binaries[1:], ('PySide6/QtCore' + suffix, 'fixture', 'EXTENSION')]):
                            with self.assertRaisesRegex(ValueError, 'PySide6.QtCore'):
                                runpy.run_path(spec, init_globals=scope)
                for missing in ('ai_usage_tracker.qtapp.dialog', 'PySide6/QtWidgets',
                                'Security' if arch else 'win32cred'):
                    with self.subTest(missing=missing):
                        entries = graph.pure if missing in modules else graph.binaries
                        entry = next(row for row in entries if row[0].startswith(missing))
                        entries.remove(entry)
                        with self.assertRaisesRegex(ValueError, missing.replace('/', '.')):
                            runpy.run_path(spec, init_globals=scope)
                        entries.append(entry)
                if target == 'windows-x64':
                    graph.binaries.remove(('win32cred.pyd', 'fixture', 'EXTENSION'))
                    for dest, kind in [('other/win32cred.pyd', 'EXTENSION'),
                                       ('win32cred.dll', 'EXTENSION'),
                                       ('win32cred.pyd.bak', 'EXTENSION'),
                                       ('win32cred.cp311-win_amd64.pyd', 'EXTENSION'),
                                       ('win32cred.cp312-win_arm64.pyd', 'EXTENSION'),
                                       ('win32cred.so', 'EXTENSION'),
                                       ('win32/nested/win32cred.pyd', 'EXTENSION'),
                                       ('win32/win32cred.pyd', 'BINARY'),
                                       ('win32/win32cred.dll', 'EXTENSION')]:
                        with self.subTest(dest=dest, kind=kind), patch.object(
                                graph, 'binaries', [*graph.binaries, (dest, 'fixture', kind)]):
                            with self.assertRaisesRegex(ValueError, 'win32cred'):
                                runpy.run_path(spec, init_globals=scope)
                    for dest in (r'win32\win32cred.pyd', 'win32/win32cred.pyd',
                                 'win32cred.cp312-win_amd64.pyd', 'win32/win32cred.cp312-win_amd64.pyd'):
                        with self.subTest(dest=dest), patch.object(
                                graph, 'binaries', [*graph.binaries, (dest, 'fixture', 'EXTENSION')]):
                            runpy.run_path(spec, init_globals=scope)


class FreezeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / 'fresh output'
        self.enterContext(patch.object(freeze, 'native_target', return_value='windows-x64'))
        self.enterContext(patch.object(freeze, 'dependencies'))
        self.run_freezer = self.enterContext(patch.object(subprocess, 'run'))

    def test_wrong_host(self) -> None:
        with self.assertRaisesRegex(ValueError, 'native'):
            freeze.build('macos-x64', TAG, self.out)
        self.run_freezer.assert_not_called()

    def test_missing_packaging_input(self) -> None:
        with patch.object(freeze, 'TOOLS', self.out), self.assertRaisesRegex(ValueError, 'desktop.spec'):
            freeze.build('windows-x64', TAG, self.out)
        self.run_freezer.assert_not_called()

    def test_wrong_version(self) -> None:
        with self.assertRaisesRegex(ValueError, 'VERSION'):
            freeze.build('windows-x64', 'v99.99.99', self.out)
        self.run_freezer.assert_not_called()

    def test_existing_destination(self) -> None:
        self.out.mkdir()
        with self.assertRaises(FileExistsError):
            freeze.build('windows-x64', TAG, self.out)
        self.run_freezer.assert_not_called()

    def test_failed_process(self) -> None:
        self.run_freezer.side_effect = subprocess.CalledProcessError(1, 'PyInstaller')
        with self.assertRaises(subprocess.CalledProcessError):
            freeze.build('windows-x64', TAG, self.out)
        self.assertTrue(self.run_freezer.call_args.kwargs['check'])

    def test_missing_output(self) -> None:
        with self.assertRaisesRegex(ValueError, 'exe'):
            freeze.build('windows-x64', TAG, self.out)

    def test_native_layouts(self) -> None:
        for target in ('windows-x64', 'macos-arm64', 'macos-x64'):
            with self.subTest(target=target), patch.object(freeze, 'native_target', return_value=target):
                output = self.out / target
                mac = target.startswith('macos')
                product = output / 'dist' / (NAME + '.app' if mac else NAME)
                base = product / 'Contents' if mac else product
                libs = base / 'Frameworks' if mac else base / '_internal'
                data = base / 'Resources' if mac else libs
                plugin = 'libqcocoa.dylib' if mac else 'qwindows.dll'
                location = libs / ('PySide6/Qt/plugins' if mac else 'PySide6/plugins') / 'platforms' / plugin

                def populate(*args, **kwargs) -> None:
                    files = [base / 'MacOS' / NAME if mac else base / (NAME + '.exe'),
                             data / 'tzdata/zoneinfo/UTC', location]
                    if not mac:
                        files.append(libs / 'PySide6/opengl32sw.dll')
                    for part in ('Core', 'Gui', 'Widgets'):
                        files.append(libs / (f'Qt{part}.framework/Versions/A/Qt{part}' if mac
                                             else f'PySide6/Qt6{part}.dll'))
                    for path in files:
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(b'fixture')
                    for name in (*freeze.DATA, *notices.files(mac)):
                        (data / name).parent.mkdir(parents=True, exist_ok=True)
                        (data / name).write_bytes((freeze.ROOT / name).read_bytes())
                    if mac:
                        (base / 'Info.plist').write_bytes(plistlib.dumps({'LSUIElement': True,
                            'CFBundleIdentifier': freeze.IDENTIFIER, 'CFBundleExecutable': NAME}))

                self.run_freezer.side_effect = populate
                self.enterContext(patch.object(freeze, 'RENDERER_SIZE', len(b'fixture')))
                self.enterContext(patch.object(freeze, 'RENDERER_SHA256', hashlib.sha256(b'fixture').hexdigest()))
                self.assertEqual(freeze.build(target, TAG, output), product)
                if not mac:
                    dll = libs / 'PySide6/opengl32sw.dll'
                    dll.unlink()
                    with self.assertRaisesRegex(ValueError, 'opengl32sw'):
                        freeze.verify(product, mac)
                    freeze.verify(product, mac, smoke=True)
                    dll.write_bytes(b'fixture')
                cmd = self.run_freezer.call_args.args[0]
                self.assertIn('PyInstaller', cmd)
                self.assertIn(target, cmd)
                folder = data / notices.DIRECTORY
                extra = folder / ('pywin32.txt' if mac else 'pyobjc-core.txt')
                extra.write_bytes((freeze.ROOT / notices.DIRECTORY / extra.name).read_bytes())
                with self.assertRaisesRegex(ValueError, 'Unexpected notices'):
                    freeze.verify(product, mac)
                extra.unlink()
                notice = folder / ('pyobjc-core.txt' if mac else 'pywin32.txt')
                content = notice.read_bytes()
                notice.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError, notice.name):
                    freeze.verify(product, mac)
                notice.unlink()
                with self.assertRaisesRegex(ValueError, notice.name):
                    freeze.verify(product, mac)
                if sys.platform != 'win32':
                    notice.symlink_to(freeze.ROOT / notices.DIRECTORY / notice.name)
                    with self.assertRaisesRegex(ValueError, notice.name):
                        freeze.verify(product, mac)
                    notice.unlink()
                notice.write_bytes(content)
                wrong = libs / ('PySide6/plugins/platforms' if mac else 'other/platforms') / plugin
                wrong.parent.mkdir(parents=True)
                location.rename(wrong)
                with self.assertRaisesRegex(ValueError, plugin):
                    freeze.verify(product, mac)
                if sys.platform != 'win32':
                    location.symlink_to(wrong)
                    freeze.verify(product, mac)
                    location.unlink()
                wrong.unlink()
                with self.assertRaisesRegex(ValueError, plugin):
                    freeze.verify(product, mac)
