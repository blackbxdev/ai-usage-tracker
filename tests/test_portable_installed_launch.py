"""Exercise the installed-product contract without starting any processes."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from tools.packaging import installed_launch as launch


class InstalledLaunchTests(unittest.TestCase):
    def setUp(self) -> None:
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = base / 'AI Usage Tracker.app'
        self.exe = self.root / 'Contents/MacOS/AI Usage Tracker'
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(b'normal')
        self.exe.chmod(0o700)
        self.target = 'macos-arm64'
        self.native = self.enterContext(patch.object(launch, 'native_target', return_value=self.target))
        self.enterContext(patch.dict(os.environ, {
            'GITHUB_ACTIONS': 'true', 'GITHUB_EVENT_NAME': 'pull_request',
            'RUNNER_ENVIRONMENT': 'github-hosted', 'RUNNER_OS': 'macOS', 'RUNNER_ARCH': 'ARM64',
            'RUNNER_TEMP': str(base), 'QT_PLUGIN_PATH': 'bad', 'PYTHONPATH': 'bad',
            'GITHUB_TOKEN': 'synthetic', 'PATH': 'bad', 'AI_USAGE_TRACKER_SMOKE': 'bad',
        }))
        self.now = 0.0
        self.child = Mock(pid=1234)
        self.child.poll.return_value = None
        self.child.wait.return_value = 0
        self.spawn = Mock(return_value=self.child)
        self.verify = Mock(return_value=True)
        self.ready = Mock(return_value=launch.ResponsiveUI(1234, self.exe))
        self.quit = Mock(return_value=True)

    def supervise(self, *, disposable: bool = True) -> None:
        launch.supervise(self.root, self.target, disposable=disposable, verify=self.verify,
                         spawn=self.spawn, ready=self.ready, request_quit=self.quit, clock=lambda: self.now)

    def test_direct_launch_with_private_empty_directories(self) -> None:
        def spawn(argv: list[str], *, env: dict[str, str], cwd: Path, **options: int) -> Mock:
            self.verify.assert_called_once_with(self.root, self.target)
            self.assertEqual(argv, [str(self.exe)])
            self.assertEqual(options, dict(shell=False, close_fds=True, stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            self.assertEqual(set(env), {'HOME', 'USERPROFILE', 'TMP', 'TEMP', 'TMPDIR',
                                        'APPDATA', 'LOCALAPPDATA', 'CLAUDE_CONFIG_DIR', 'PATH'})
            self.assertEqual(env.pop('PATH'), '/usr/bin:/bin')
            self.assertEqual(len({cwd, Path(env['HOME']), Path(env['TMP'])}), 3)
            for directory in [cwd, *map(Path, env.values())]:
                self.assertTrue(directory.is_absolute() and directory.is_relative_to(cwd.parent))
                self.assertFalse(directory.is_relative_to(self.root))
                self.assertEqual(list(directory.iterdir()), [])
            return self.child

        self.spawn.side_effect = spawn
        self.supervise()
        self.assertFalse(self.spawn.call_args.kwargs['cwd'].exists())
        self.ready.assert_called_once_with(self.child, self.exe, 45)
        self.quit.assert_called_once_with(self.child, self.ready.return_value, 10)
        self.child.wait.assert_called_once_with(timeout=10)
        self.child.kill.assert_not_called()
        self.assertEqual(self.verify.call_args_list, [call(self.root, self.target)] * 2)

    def test_windows_uses_installed_path_and_system_path_only(self) -> None:
        self.target = self.native.return_value = 'windows-x64'
        base = self.root.parent
        self.root = base / 'Programs/AI Usage Tracker'
        self.root.mkdir(parents=True)
        self.exe = self.root / 'AI Usage Tracker.exe'
        self.exe.write_bytes(b'normal')
        self.ready.return_value = launch.ResponsiveUI(1234, self.exe)
        os.environ.update(RUNNER_OS='Windows', RUNNER_ARCH='X64', LOCALAPPDATA=str(base),
                          SystemRoot=str(base / 'Windows'))
        self.supervise()
        self.assertEqual(self.spawn.call_args.args, ([str(self.exe)],))
        env = self.spawn.call_args.kwargs['env']
        self.assertEqual(env['PATH'], str(base / 'Windows/System32'))
        self.assertNotEqual(env['LOCALAPPDATA'], str(base))

    def test_reject_context_before_verification(self) -> None:
        for key, value in [('RUNNER_ENVIRONMENT', 'self-hosted'), ('GITHUB_EVENT_NAME', 'push'),
                           ('RUNNER_OS', 'Windows'), ('RUNNER_ARCH', 'X64'), ('GITHUB_ACTIONS', '')]:
            with patch.dict(os.environ, {key: value}), self.assertRaises(launch.LaunchError):
                self.supervise()
        with self.assertRaises(launch.LaunchError):
            self.supervise(disposable=False)
        self.native.return_value = 'macos-x64'
        with self.assertRaises(launch.LaunchError):
            self.supervise()
        self.verify.assert_not_called()
        self.spawn.assert_not_called()

    def test_refuse_scratch_in_payload_or_missing_executable(self) -> None:
        with patch.dict(os.environ, RUNNER_TEMP=str(self.root)), self.assertRaises(launch.LaunchError):
            self.supervise()
        self.exe.rename(self.exe.with_name('smoke'))
        with self.assertRaises(launch.LaunchError):
            self.supervise()
        self.spawn.assert_not_called()

    def test_verifier_must_affirm_normal_detached_payload(self) -> None:
        self.verify.return_value = None
        with self.assertRaises(launch.LaunchError):
            self.supervise()
        self.spawn.assert_not_called()

    def test_mutation_after_verified_launch(self) -> None:
        self.verify.side_effect = lambda root, target: self.exe.read_bytes() == b'normal'
        self.child.wait.side_effect = lambda timeout: self.exe.write_bytes(b'')
        with self.assertRaisesRegex(launch.LaunchError, 'payload'):
            self.supervise()
        self.child.kill.assert_not_called()

    def test_no_quit_for_ambiguous_or_foreign_ui(self) -> None:
        for evidence in [None, True, launch.ResponsiveUI(42, self.exe), launch.ResponsiveUI(1234, self.root)]:
            self.ready.return_value = evidence
            with self.assertRaises(launch.LaunchError):
                self.supervise()
        self.quit.assert_not_called()
        self.assertEqual(self.child.kill.call_count, 4)
        self.assertEqual(self.child.wait.call_args_list, [call(timeout=5)] * 4)

    def test_early_zero_is_not_quit(self) -> None:
        self.child.poll.side_effect = [None, 0, 0]
        with self.assertRaises(launch.LaunchError):
            self.supervise()
        self.quit.assert_not_called()
        self.child.kill.assert_not_called()

    def test_changed_handle_identity_never_signalled(self) -> None:
        def changed(*args: object) -> launch.ResponsiveUI:
            self.child.pid = 5678
            return self.ready.return_value

        self.ready.side_effect = changed
        with self.assertRaises(launch.LaunchError):
            self.supervise()
        self.quit.assert_not_called()
        self.child.kill.assert_not_called()
        self.child.wait.assert_not_called()

    def test_late_acceptance_leaves_only_cleanup_budget(self) -> None:
        self.quit.side_effect = lambda *a: self.advance(10) or True
        with self.assertRaises(TimeoutError):
            self.supervise()
        self.child.kill.assert_called_once_with()
        self.child.wait.assert_called_once_with(timeout=5)

    def test_rejected_quit_even_when_cleanup_returns_zero(self) -> None:
        self.quit.return_value = 1
        with self.assertRaises(launch.LaunchError):
            self.supervise()
        self.child.kill.assert_called_once_with()
        self.child.wait.assert_called_once_with(timeout=5)

    def test_nonzero_exit_already_reaped(self) -> None:
        self.child.wait.return_value = -9
        with self.assertRaises(launch.LaunchError):
            self.supervise()
        self.child.kill.assert_not_called()

    def test_launch_and_quit_time_count_against_budgets(self) -> None:
        self.spawn.side_effect = lambda *a, **kw: self.advance(2) or self.child
        self.quit.side_effect = lambda *a: self.advance(3) or True
        self.supervise()
        self.ready.assert_called_once_with(self.child, self.exe, 43)
        self.child.wait.assert_called_once_with(timeout=7)

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def test_late_readiness_cannot_pass(self) -> None:
        self.ready.side_effect = lambda *a: self.advance(45) or self.ready.return_value
        with self.assertRaises(TimeoutError):
            self.supervise()
        self.quit.assert_not_called()
        self.child.kill.assert_called_once_with()

    def test_late_zero_cannot_pass(self) -> None:
        self.child.wait.side_effect = lambda timeout: self.advance(timeout) or 0
        with self.assertRaises(TimeoutError):
            self.supervise()
        self.child.kill.assert_not_called()

    def test_timed_out_wait_forces_bounded_reap(self) -> None:
        self.child.wait.side_effect = [subprocess.TimeoutExpired('fixture', 10), 0]
        self.child.kill.side_effect = lambda: self.advance(1)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.supervise()
        self.assertEqual(self.child.wait.call_args_list, [call(timeout=10), call(timeout=4)])

    def test_adapter_exception_and_failed_kill_still_attempt_reap(self) -> None:
        self.ready.side_effect = RuntimeError('adapter')
        self.child.kill.side_effect = OSError('kill')
        with self.assertRaisesRegex(OSError, 'kill'):
            self.supervise()
        self.child.wait.assert_called_once_with(timeout=5)
