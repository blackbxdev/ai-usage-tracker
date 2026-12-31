"""Exercise the desktop spec with synthetic PyInstaller lists only."""

import json
import runpy
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from tools.packaging import freeze


class FreezerInputs(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.work = self.root / 'work/desktop'
        self.work.mkdir(parents=True)
        (self.root / 'dist').mkdir()
        self.report = self.work / 'freezer-inputs.json'
        self.api = Mock()
        self.graph = self.api.Analysis.return_value
        names = 'qtapp qtapp.__main__ qtapp.host qtapp.dialog qtapp.forms qtapp.preview qtapp.preferences '
        names += 'portable config scheduler windows windows.services windows.tray'
        modules = ['ai_usage_tracker.' + name for name in names.split()]
        modules.extend(['PySide6.QtCore', 'PySide6.QtGui', 'PySide6.QtWidgets', 'tzdata', 'win32cred'])
        self.graph.pure = [(name, '/private/source.py', 'PYMODULE') for name in modules]
        self.graph.pure.append(('example', '-', 'PYMODULE-1'))
        self.graph.binaries = []
        self.graph.scripts = [('pyi_rth_example', r'C:\private\hook.py', 'PYSOURCE-2'),
                              ('launcher', '/private/launcher.py', 'PYSOURCE')]
        hooks = Mock()
        hooks.collect_data_files.return_value = hooks.collect_submodules.return_value = []
        self.enterContext(patch.dict(sys.modules, {'PyInstaller.utils.hooks': hooks}))
        self.enterContext(patch.object(sys, 'path', sys.path.copy()))
        self.enterContext(patch.object(freeze, 'checked_target'))
        self.enterContext(patch.object(freeze.metadata, 'version', return_value='6.19.0'))

    def spec(self, *options: str) -> None:
        scope = {'SPECPATH': str(freeze.TOOLS), 'DISTPATH': str(self.root / 'dist'),
                 'workpath': str(self.work), 'Analysis': self.api.Analysis, 'PYZ': self.api.PYZ,
                 'EXE': self.api.EXE, 'COLLECT': self.api.COLLECT}
        with patch.object(sys, 'argv', ['desktop.spec', 'windows-x64', 'v3.0.0', *options]):
            runpy.run_path(str(freeze.TOOLS / 'desktop.spec'), init_globals=scope)

    def test_capture_preserves_constructor_inputs(self) -> None:
        pure, scripts = self.graph.pure.copy(), self.graph.scripts.copy()
        self.spec('--freezer-inputs')
        self.assertEqual((self.graph.pure, self.graph.scripts), (pure, scripts))
        self.assertIs(self.api.PYZ.call_args.args[0], self.graph.pure)
        self.assertIs(self.api.EXE.call_args.args[1], self.graph.scripts)
        self.assertEqual(len(self.api.Analysis.call_args.args[0]), 1)
        raw = self.report.read_bytes()
        self.assertNotIn(b'private', raw)
        report = json.loads(raw)
        self.assertEqual((report['schema'], report['target'], report['tag']), (1, 'windows-x64', 'v3.0.0'))
        self.assertEqual(report['counts'], {'pyz': len(pure), 'scripts': 2})
        self.assertEqual(report['scripts'], [{'name': n, 'kind': k} for n, _, k in scripts])
        self.assertEqual(report['pyz'], [{'name': n, 'kind': k} for n, _, k in sorted(pure)])

    def test_deterministic_across_source_roots_and_module_order(self) -> None:
        self.spec('--freezer-inputs')
        first = self.report.read_bytes()
        self.report.unlink()
        self.graph.pure = [(n, '/other/file.py', k) for n, _, k in reversed(self.graph.pure)]
        self.spec('--freezer-inputs')
        self.assertEqual(first, self.report.read_bytes())

    def test_default_and_probe_are_isolated(self) -> None:
        self.spec()
        self.spec('--smoke')
        with self.assertRaises(ValueError):
            self.spec('--smoke', '--freezer-inputs')
        self.assertFalse(self.report.exists())

    def test_build_forwards_only_explicit_flag(self) -> None:
        with (patch.object(freeze, 'dependencies'), patch.object(freeze, 'verify'),
              patch.object(freeze.subprocess, 'run') as run):
            freeze.build('windows-x64', 'v3.0.0', self.root / 'fresh', freezer_inputs=True)
            self.assertEqual(run.call_args.args[0][-1], '--freezer-inputs')
            with self.assertRaises(ValueError):
                freeze.build('windows-x64', 'v3.0.0', self.root / 'probe', smoke=True, freezer_inputs=True)
            run.assert_called_once()

    def test_invalid_modules(self) -> None:
        for name in ('../bad', 'C:\\bad', 'a..b', 'a/b', 'a\n', 'é', '2a', 'a' * 256, 'tzdata', 'TZDATA'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                with patch.object(self.graph, 'pure', self.graph.pure + [(name, '-', 'PYMODULE')]):
                    self.spec('--freezer-inputs')
        self.assertFalse(self.report.exists())

    def test_malformed_rows_and_wrong_roles(self) -> None:
        launcher = self.graph.scripts[-1]
        for rows in ([], [()], [launcher, launcher], [launcher, self.graph.scripts[0]],
                     [('launcher', None, 'PYSOURCE')], [('launcher', 'x', 'PYMODULE')],
                     [('launcher', 'x', 'PYSOURCE-3')], [('frozen_probe', 'x', 'PYSOURCE'), launcher],
                     [launcher] * 10001):
            with self.subTest(count=len(rows)), patch.object(self.graph, 'scripts', rows), self.assertRaises(ValueError):
                self.spec('--freezer-inputs')
        self.assertFalse(self.report.exists())

    def test_existing_output_survives(self) -> None:
        self.report.write_bytes(b'old')
        with self.assertRaises(ValueError):
            self.spec('--freezer-inputs')
        self.assertEqual(self.report.read_bytes(), b'old')

    def test_wrong_workspace_rejected(self) -> None:
        self.work = self.root / 'dist/work/desktop'
        self.work.mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.spec('--freezer-inputs')
        self.assertEqual(list(self.work.iterdir()), [])

    def test_workspace_alias_rejected(self) -> None:
        if sys.platform == 'win32':
            info = Mock(st_mode=self.work.stat().st_mode, st_file_attributes=0x400)
            self.enterContext(patch.object(Path, 'lstat', return_value=info))
        else:
            self.work.rmdir()
            self.work.symlink_to(self.root / 'dist', target_is_directory=True)
        with self.assertRaises(ValueError):
            self.spec('--freezer-inputs')
        self.assertEqual(list((self.root / 'dist').iterdir()), [])
