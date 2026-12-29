import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.ci import desktop


class DesktopSmoke(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.worker = self.root / 'worker.py'

    def test_partial_checkout(self) -> None:
        self.assertEqual(desktop.phases(self.root, 'windows'), ['backend'])
        for package in ('windows', 'qtapp'):
            path = self.root / 'ai_usage_tracker' / package
            path.mkdir(parents=True)
            (path / '__init__.py').touch()
        self.assertEqual(desktop.phases(self.root, 'macos'), ['backend', 'qtapp'])
        self.assertEqual(desktop.phases(self.root, 'windows'), ['backend', 'qtapp', 'windows'])

    def test_missing_expected_module(self) -> None:
        with self.assertRaises(FileNotFoundError):
            desktop.phases(self.root, 'windows', ('qtapp',))
        for marker in ('requirements-macos.txt', 'requirements-qt.txt', 'tests/test_portable_windows.py',
                       'ai_usage_tracker/windows/tray.py'):
            with self.subTest(marker=marker):
                path = self.root / marker
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
                with self.assertRaises(FileNotFoundError):
                    desktop.phases(self.root, 'macos' if 'macos' in marker else 'windows')
                path.unlink()

    def test_isolated_worker(self) -> None:
        self.worker.write_text('import os, pathlib, sys\n'
                               'assert "SENTINEL" not in os.environ\n'
                               'assert pathlib.Path.home().samefile(pathlib.Path.cwd())\n'
                               'print("completed", sys.argv[1])\n')
        with patch.dict('os.environ', SENTINEL='synthetic'):
            desktop.run(self.worker, 'backend')

    def test_skip_or_early_exit_is_not_success(self) -> None:
        for code in ('print("skipped")', 'raise SystemExit(0)', 'print("completed qtapp")'):
            self.worker.write_text(code)
            with self.assertRaises(RuntimeError):
                desktop.run(self.worker, 'backend')

    def test_failure_after_marker(self) -> None:
        self.worker.write_text('print("completed backend"); raise SystemExit(2)')
        with self.assertRaises(subprocess.CalledProcessError):
            desktop.run(self.worker, 'backend')

    def test_hung_worker(self) -> None:
        self.worker.write_text('import threading; threading.Event().wait()')
        with self.assertRaises(subprocess.TimeoutExpired):
            desktop.run(self.worker, 'backend', timeout=0.2)
