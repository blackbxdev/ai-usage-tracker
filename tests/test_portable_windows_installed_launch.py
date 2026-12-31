"""Synthetic Windows desktop; exercise the real installed-launch supervisor."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

from tools.packaging import installed, installed_launch, windows_installed_launch as windows
from tools.packaging.installed_launch import LaunchError


class WindowsLaunchTests(unittest.TestCase):
    def setUp(self) -> None:
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base / 'Programs/AI Usage Tracker'
        self.root.mkdir(parents=True)
        self.exe = self.root / 'AI Usage Tracker.exe'
        self.exe.write_bytes(b'synthetic')
        self.report = base / 'report'
        self.report.write_bytes(b'original')
        self.enterContext(patch.dict(os.environ, GITHUB_ACTIONS='true', GITHUB_EVENT_NAME='pull_request',
                                     RUNNER_ENVIRONMENT='github-hosted', RUNNER_OS='Windows', RUNNER_ARCH='X64',
                                     RUNNER_TEMP=str(base), SystemRoot=str(base), LOCALAPPDATA=str(base),
                                     DESKTOP_INVENTORY=str(self.report), QT_PLUGIN_PATH='bad'))
        self.enterContext(patch.object(installed_launch, 'native_target', return_value='windows-x64'))
        self.verify = self.enterContext(patch.object(installed, 'verify', return_value=None))
        self.spawn = self.enterContext(patch.object(subprocess, 'Popen'))
        self.child = self.spawn.return_value
        self.child.pid = 17
        self.child.poll.return_value = None
        self.child.wait.return_value = 0
        self.os = self.enterContext(patch.object(windows, '_Desktop')).return_value
        self.os.image.return_value = self.exe
        self.os.windows.return_value = [30]
        self.os.owner.return_value = (23, 17)
        self.os.visible.return_value = True
        self.os.welcome.return_value = True
        self.os.thread_owner.return_value = 17
        self.os.ping.return_value = True
        self.os.quit.return_value = True
        self.now = 0.0
        self.enterContext(patch.object(windows, 'monotonic', lambda: self.now))
        self.enterContext(patch.object(windows, 'sleep', self.advance))

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def launch(self) -> None:
        windows.launch(self.root, 'v3.0.0', disposable=True)

    def test_verified_lifecycle(self) -> None:
        self.os.windows.side_effect = [[], [30, 40], [30], [30]]
        self.os.owner.side_effect = lambda hwnd: (23, 17) if hwnd == 30 else (90, 91)
        self.launch()
        self.assertEqual(self.verify.call_args_list, [call(self.root, 'windows-x64', 'v3.0.0')] * 2)
        self.assertEqual(self.spawn.call_args.args, ([str(self.exe)],))
        options = self.spawn.call_args.kwargs
        self.assertFalse(options['shell'])
        self.assertNotIn('QT_PLUGIN_PATH', options['env'])
        self.assertNotIn('DESKTOP_INVENTORY', options['env'])
        self.assertEqual(Path(options['env']['HOME']).parent, options['cwd'].parent)
        self.assertFalse(options['cwd'].exists())
        self.assertTrue(all(c == call(30) for c in self.os.welcome.call_args_list))
        self.os.ping.assert_called_once_with(30, 1000)
        self.os.quit.assert_called_once_with(23)
        self.child.wait.assert_called_once_with(timeout=10)
        self.child.kill.assert_not_called()

    def test_requires_disposable_pr(self) -> None:
        with self.assertRaises(LaunchError):
            windows.launch(self.root, 'v3.0.0', disposable=False)
        self.spawn.assert_not_called()

    def test_no_foreign_inspection_or_signal(self) -> None:
        self.os.owner.return_value = (23, 18)
        with self.assertRaises(TimeoutError):
            self.launch()
        self.assertEqual(self.now, 45)
        self.os.welcome.assert_not_called()
        self.os.ping.assert_not_called()
        self.os.quit.assert_not_called()
        self.child.kill.assert_called_once_with()
        self.child.wait.assert_called_once_with(timeout=5)

    def test_wrong_image(self) -> None:
        self.os.image.return_value = self.root / 'other.exe'
        with self.assertRaises(LaunchError):
            self.launch()
        self.os.windows.assert_not_called()
        self.os.ping.assert_not_called()

    def test_competing_window(self) -> None:
        self.os.windows.return_value = [30, 31]
        with self.assertRaises(LaunchError):
            self.launch()
        self.os.ping.assert_not_called()

    def test_not_welcome(self) -> None:
        self.os.welcome.return_value = False
        with self.assertRaises(LaunchError):
            self.launch()
        self.os.ping.assert_not_called()

    def test_thread_not_owned(self) -> None:
        self.os.thread_owner.return_value = 99
        with self.assertRaises(LaunchError):
            self.launch()
        self.os.ping.assert_not_called()

    def test_changed_owner_before_probe(self) -> None:
        self.os.owner.side_effect = [(23, 17), (23, 91)]
        with self.assertRaises(LaunchError):
            self.launch()
        self.os.ping.assert_not_called()

    def test_changed_window_before_quit(self) -> None:
        self.os.windows.side_effect = [[30], [30], [31]]
        with self.assertRaises(LaunchError):
            self.launch()
        self.os.quit.assert_not_called()

    def test_unresponsive(self) -> None:
        self.os.ping.return_value = False
        with self.assertRaises(LaunchError):
            self.launch()
        self.os.quit.assert_not_called()
        self.child.kill.assert_called_once_with()

    def test_exit_during_probe(self) -> None:
        def exit_during_ping(hwnd: int, timeout: int) -> bool:
            self.child.poll.return_value = 0
            return True

        self.os.ping.side_effect = exit_during_ping
        with self.assertRaises(LaunchError):
            self.launch()
        self.os.quit.assert_not_called()
        self.child.kill.assert_not_called()
        self.child.wait.assert_called_once_with(timeout=5)

    def test_rejected_quit(self) -> None:
        self.os.quit.return_value = False
        with self.assertRaises(LaunchError):
            self.launch()
        self.child.kill.assert_called_once_with()
        self.assertFalse(self.spawn.call_args.kwargs['cwd'].exists())

    def test_quit_timeout_is_failure_even_after_cleanup(self) -> None:
        self.child.wait.side_effect = [subprocess.TimeoutExpired('fixture', 10), 0]
        with self.assertRaises(subprocess.TimeoutExpired):
            self.launch()
        self.assertEqual(self.child.wait.call_args_list, [call(timeout=10), call(timeout=5)])
        self.child.kill.assert_called_once_with()

    def test_failed_precheck(self) -> None:
        self.verify.side_effect = installed.PreflightError('fixture')
        with self.assertRaises(installed.PreflightError):
            self.launch()
        self.spawn.assert_not_called()

    def test_failed_postcheck(self) -> None:
        self.verify.side_effect = [None, installed.PreflightError('fixture')]
        with self.assertRaises(installed.PreflightError):
            self.launch()
        self.child.wait.assert_called_once_with(timeout=10)

    def test_changed_report(self) -> None:
        def replace_report(thread: int) -> bool:
            self.report.write_bytes(b'replacement')
            return True

        self.os.quit.side_effect = replace_report
        with self.assertRaises(LaunchError):
            self.launch()
