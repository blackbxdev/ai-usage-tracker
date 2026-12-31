import os
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from tools.packaging.freeze import NAME, native_target

RUNNERS: Final = {'windows-x64': ('Windows', 'X64'), 'macos-arm64': ('macOS', 'ARM64'),
                  'macos-x64': ('macOS', 'X64')}


class LaunchError(RuntimeError):
    pass


class Child(Protocol):
    pid: int

    def poll(self) -> int | None: ...
    def kill(self) -> None: ...
    def wait(self, *, timeout: float) -> int: ...


@dataclass(frozen=True, slots=True)
class ResponsiveUI:
    """Attestation of one unambiguous, responsive first-run UI, with observed OS identity."""

    pid: int
    executable: Path


def _paths(root: Path, target: str, disposable: bool) -> tuple[Path, Path]:
    runner = os.getenv('RUNNER_OS'), os.getenv('RUNNER_ARCH')
    if (disposable is not True or os.getenv('GITHUB_ACTIONS') != 'true'
            or os.getenv('GITHUB_EVENT_NAME') != 'pull_request'
            or os.getenv('RUNNER_ENVIRONMENT') != 'github-hosted'
            or RUNNERS.get(target) != runner or native_target() != target):
        raise LaunchError('Requires matching disposable GitHub-hosted PR runner')

    scratch = Path(os.environ['RUNNER_TEMP'])
    if not scratch.is_absolute() or not scratch.is_dir() or not root.is_absolute():
        raise LaunchError('Expected absolute installation and runner paths')
    scratch = scratch.resolve(strict=True)
    if scratch.is_relative_to(root) or root.resolve(strict=True) != root:
        raise LaunchError('Unsafe runner or installation path')
    if target == 'windows-x64':
        if root != Path(os.environ['LOCALAPPDATA']) / 'Programs' / NAME:
            raise LaunchError('Expected per-user installation')
        exe = root / f'{NAME}.exe'
    else:
        if root.name != f'{NAME}.app' or not root.is_relative_to(scratch):
            raise LaunchError('Expected copied application under runner temp')
        exe = root / 'Contents' / 'MacOS' / NAME
        if not os.access(exe, os.X_OK):
            raise LaunchError('Missing executable permission')
    if not exe.is_file() or exe.resolve(strict=True) != exe or exe.stat().st_size == 0:
        raise LaunchError('Invalid installed executable')
    return exe, scratch


def _environment(work: Path, target: str) -> dict[str, str]:
    for name in ('home', 'cwd', 'temp', 'roaming', 'local', 'claude'):
        (work / name).mkdir(mode=0o700)
    home, temp = str(work / 'home'), str(work / 'temp')
    env = dict(HOME=home, USERPROFILE=home, TEMP=temp, TMP=temp, TMPDIR=temp,
               APPDATA=str(work / 'roaming'), LOCALAPPDATA=str(work / 'local'),
               CLAUDE_CONFIG_DIR=str(work / 'claude'), PATH='/usr/bin:/bin')
    if target == 'windows-x64':
        system = Path(os.environ['SystemRoot'])
        if not system.is_absolute() or ';' in str(system):
            raise LaunchError('Invalid SystemRoot')
        env.update(SystemRoot=str(system), PATH=str(system / 'System32'))
    return env


def _cleanup(child: Child, clock: Callable[[], float]) -> None:
    deadline = clock() + 5
    try:
        if child.poll() is None:
            child.kill()
    finally:
        child.wait(timeout=max(0, deadline - clock()))
    if clock() >= deadline:
        raise TimeoutError('Child cleanup exceeded deadline')


def supervise(root: Path, target: str, *, disposable: bool, verify: Callable[[Path, str], bool],
              spawn: Callable[..., Child], ready: Callable[[Child, Path, float], ResponsiveUI | None],
              request_quit: Callable[[Child, ResponsiveUI, float], bool],
              clock: Callable[[], float] = time.monotonic) -> None:
    """Return only after orderly exit and verification; abort packaging on any exception.

    Caller confirms an empty disposable account. verify must compare the normal installed
    tree to the same trusted inventory both times and confirm DMG detachment on Mac.
    spawn transfers exclusive ownership of a new Popen child. Both native adapters must
    bound all calls by the supplied remaining seconds. ready must measure responsiveness,
    not just liveness. request_quit must revalidate ownership immediately before delivery
    and return True only for an accepted orderly request, never forced termination.
    """
    def remaining(deadline: float) -> float:
        seconds = deadline - clock()
        if seconds <= 0:
            raise TimeoutError('Installed launch deadline exceeded')
        return seconds

    exe, scratch = _paths(root, target, disposable)
    if verify(root, target) is not True:
        raise LaunchError('Unverified installed payload')
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        work = Path(directory)
        env = _environment(work, target)
        deadline = clock() + 45
        child = spawn([str(exe)], cwd=work / 'cwd', env=env, shell=False, close_fds=True,
                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pid = child.pid
        if type(pid) is not int or pid <= 0:
            raise LaunchError('Invalid child identity')
        reaped = False
        try:
            if child.poll() is not None:
                raise LaunchError('Expected a live child')
            ui = ready(child, exe, remaining(deadline))
            if (type(ui) is not ResponsiveUI or type(ui.pid) is not int or ui.pid != pid
                    or ui.executable != exe or child.pid != pid or child.poll() is not None):
                raise LaunchError('No responsive UI for live installed child')
            remaining(deadline)
            deadline = clock() + 10
            if request_quit(child, ui, remaining(deadline)) is not True or child.pid != pid:
                raise LaunchError('Orderly quit not accepted')
            status = child.wait(timeout=remaining(deadline))
            reaped = True
            remaining(deadline)
            if type(status) is not int or status != 0:
                raise LaunchError('Installed child did not exit cleanly')
        finally:
            if not reaped and child.pid == pid:
                _cleanup(child, clock)
    if verify(root, target) is not True:
        raise LaunchError('Installed payload changed')
