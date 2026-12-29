import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.ci import desktop


class DesktopBaseline(unittest.TestCase):
    def git(self, *args: str) -> str:
        return subprocess.check_output(['git', *args], cwd=self.root, text=True, timeout=10).strip()

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        keep = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        self.enterContext(patch.dict(os.environ, keep, clear=True, HOME=str(self.root), USERPROFILE=str(self.root),
                                     GIT_AUTHOR_NAME='Fixture', GIT_COMMITTER_NAME='Fixture',
                                     GIT_AUTHOR_EMAIL='test@example.invalid',
                                     GIT_COMMITTER_EMAIL='test@example.invalid'))
        self.git('init', '-q', '--object-format=sha1')
        package = self.root / 'ai_usage_tracker' / 'qtapp'
        package.mkdir(parents=True)
        (package.parent / '__init__.py').touch()
        (package / '__init__.py').touch()
        self.git('add', 'ai_usage_tracker')
        self.git('commit', '-qm', 'Baseline with Qt')
        self.before = self.git('rev-parse', 'HEAD')
        self.git('rm', '-qr', 'ai_usage_tracker/qtapp')
        self.git('commit', '-qm', 'A removes Qt and all markers')
        (self.root / 'unrelated').touch()
        self.git('add', 'unrelated')
        self.git('commit', '-qm', 'B unrelated')

    def test_push_detects_removal_before_last_commit(self) -> None:
        with patch.dict('os.environ', GITHUB_EVENT_NAME='push', PUSH_BEFORE=self.before,
                        PR_BASE=self.git('rev-parse', 'HEAD^')):
            with self.assertRaisesRegex(FileNotFoundError, 'qtapp'):
                desktop.phases(self.root, 'windows', desktop.baseline(self.root))

    def test_pull_request_uses_base_not_before(self) -> None:
        with patch.dict('os.environ', GITHUB_EVENT_NAME='pull_request', PR_BASE=self.before,
                        PUSH_BEFORE=self.git('rev-parse', 'HEAD^')):
            self.assertIn('qtapp', desktop.baseline(self.root))

    def test_invalid_or_unavailable_baseline_never_falls_back(self) -> None:
        for sha in ('', 'HEAD^', '0' * 40, 'f' * 40, self.git('rev-parse', 'HEAD^{tree}')):
            with self.subTest(sha=sha), patch.dict('os.environ', GITHUB_EVENT_NAME='push',
                                                   PUSH_BEFORE=sha, PR_BASE=self.before):
                with self.assertRaises(RuntimeError):
                    desktop.baseline(self.root)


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
