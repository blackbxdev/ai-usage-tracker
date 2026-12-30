import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.packaging import smoke


class SmokeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.exe = self.root / 'desktop'

    def test_pe_machine(self) -> None:
        header = b'MZ'.ljust(60, b'\0') + (64).to_bytes(4, 'little') + b'PE\0\0'
        self.exe.write_bytes(header + b'\x64\x86')
        smoke.check_arch(self.exe, 'windows-x64')
        self.exe.write_bytes(header + b'\x64\xaa')
        with self.assertRaises(ValueError):
            smoke.check_arch(self.exe, 'windows-x64')

    def test_mach_arch(self) -> None:
        with patch.object(subprocess, 'check_output', return_value=b'arm64\n'):
            smoke.check_arch(self.exe, 'macos-arm64')
            with self.assertRaises(ValueError):
                smoke.check_arch(self.exe, 'macos-x64')

    def test_launch_requires_evidence(self) -> None:
        with patch.object(subprocess, 'run') as launch, self.assertRaises(FileNotFoundError):
            smoke.launch(self.exe, self.root)
        options = launch.call_args.kwargs
        self.assertTrue(options['check'])
        self.assertLessEqual(options['timeout'], 60)
        self.assertEqual(options['env']['HOME'], str(self.root))
        self.assertNotIn('PYTHONPATH', options['env'])
        self.assertNotIn('QT_PLUGIN_PATH', options['env'])

    def test_launch_surfaces_bounded_diagnostics_without_masking_failure(self) -> None:
        (self.root / 'frozen.log').write_bytes(b'import AppKit\nImportError\n' + b'x' * 20000)
        for failure in (subprocess.TimeoutExpired('probe', 45), subprocess.CalledProcessError(1, 'probe')):
            with (self.subTest(failure=failure), patch.object(subprocess, 'run', side_effect=failure),
                  patch.object(sys, 'stderr', io.StringIO()) as output):
                with self.assertRaises(type(failure)):
                    smoke.launch(self.exe, self.root)
                self.assertIn('import AppKit', output.getvalue())
                self.assertIn('ImportError', output.getvalue())
                self.assertLess(len(output.getvalue()), 10000)

    def test_child_records_import_failure_without_qt(self) -> None:
        probe = Path(smoke.__file__).with_name('frozen_probe.py')
        env = {key: os.environ[key] for key in ('SYSTEMROOT', 'WINDIR', 'PATH') if key in os.environ}
        env.update(HOME=str(self.root), USERPROFILE=str(self.root), FREEZE_SMOKE_HOME=str(self.root))
        result = subprocess.run([sys.executable, '-IBS', '-c',
                                 'import runpy, sys; sys.frozen=True; sys.modules["PySide6"]=None; '
                                 'runpy.run_path(sys.argv[1])', str(probe)], cwd=self.root, env=env, timeout=10)
        self.assertEqual(result.returncode, 1)
        evidence = (self.root / 'frozen.log').read_text(encoding='utf-8')
        self.assertIn('import Qt', evidence)
        self.assertIn('ModuleNotFoundError', evidence)
        self.assertFalse((self.root / 'frozen.ok').exists())
