import subprocess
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
