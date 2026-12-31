import hashlib
import os
import stat
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from time import monotonic, sleep
from typing import TYPE_CHECKING

from tools.packaging import installed, installed_launch
from tools.packaging.installed_launch import Child, LaunchError, ResponsiveUI

if TYPE_CHECKING:
    from ctypes import CDLL


class _Desktop:
    kernel: 'CDLL'
    user: 'CDLL'
    handles: ExitStack
    thread: int | None

    def __init__(self, handles: ExitStack) -> None:
        if sys.platform != 'win32':
            raise LaunchError('Expected Windows desktop')
        import ctypes as c
        from ctypes import wintypes as w

        self.handles = handles
        self.kernel = k = c.WinDLL('kernel32')
        self.user = u = c.WinDLL('user32')
        k.OpenProcess.argtypes = k.OpenThread.argtypes = (w.DWORD, w.BOOL, w.DWORD)
        k.OpenProcess.restype = k.OpenThread.restype = w.HANDLE
        k.CloseHandle.argtypes = k.GetProcessIdOfThread.argtypes = (w.HANDLE,)
        k.GetProcessIdOfThread.restype = w.DWORD
        k.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
        k.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, w.LPDWORD)
        u.GetWindowThreadProcessId.argtypes = (w.HWND, w.LPDWORD)
        u.GetWindowThreadProcessId.restype = w.DWORD
        u.IsWindowVisible.argtypes = u.IsWindowEnabled.argtypes = u.IsIconic.argtypes = (w.HWND,)
        u.GetWindowTextW.argtypes = (w.HWND, w.LPWSTR, c.c_int)
        u.SendMessageTimeoutW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT,
                                          c.POINTER(c.c_size_t))
        u.SendMessageTimeoutW.restype = c.c_ssize_t
        u.PostThreadMessageW.argtypes = (w.DWORD, w.UINT, w.WPARAM, w.LPARAM)
        self.thread = None

    def image(self, pid: int) -> Path:
        import ctypes as c

        process = self.kernel.OpenProcess(0x1000, False, pid)
        if not process:
            raise LaunchError('Cannot inspect installed process')
        try:
            path = c.create_unicode_buffer(32768)
            size = c.c_ulong(len(path))
            if not self.kernel.QueryFullProcessImageNameW(process, 0, path, c.byref(size)):
                raise LaunchError('Cannot identify installed image')
            return Path(path.value)
        finally:
            self.kernel.CloseHandle(process)

    def windows(self, deadline: float) -> list[int]:
        import win32gui

        found: list[int] = []

        def collect(hwnd: int, _: None) -> bool:
            _remaining(deadline)
            found.append(hwnd)
            return True

        win32gui.EnumWindows(collect, None)
        return found

    def owner(self, hwnd: int) -> tuple[int, int]:
        import ctypes as c

        pid = c.c_ulong()
        thread = self.user.GetWindowThreadProcessId(hwnd, c.byref(pid))
        if not thread or not pid.value:
            raise LaunchError('Unknown window owner')
        return thread, pid.value

    def visible(self, hwnd: int) -> bool:
        return bool(self.user.IsWindowVisible(hwnd))

    def welcome(self, hwnd: int) -> bool:
        import ctypes as c

        title = c.create_unicode_buffer(128)
        return bool(self.user.IsWindowEnabled(hwnd) and not self.user.IsIconic(hwnd)
                    and self.user.GetWindowTextW(hwnd, title, len(title))
                    and title.value == 'Welcome to AI Usage Tracker')

    def thread_owner(self, tid: int) -> int:
        # Retain the original GUI thread handle through WM_QUIT, not just a recyclable ID.
        if self.thread is None:
            self.thread = self.kernel.OpenThread(0x100000 | 0x0800, False, tid)
            if not self.thread:
                raise LaunchError('Cannot open GUI thread')
            self.handles.callback(self.kernel.CloseHandle, self.thread)
        if self.kernel.WaitForSingleObject(self.thread, 0) != 258:
            raise LaunchError('GUI thread not live')
        return self.kernel.GetProcessIdOfThread(self.thread)

    def ping(self, hwnd: int, milliseconds: int) -> bool:
        # WM_NULL with SMTO_BLOCK | SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT.
        return bool(self.user.SendMessageTimeoutW(hwnd, 0, 0, 0, 0x23, milliseconds, None))

    def quit(self, tid: int) -> bool:
        return bool(self.user.PostThreadMessageW(tid, 0x0012, 0, 0))


def _remaining(deadline: float) -> float:
    left = deadline - monotonic()
    if left < 0.001:
        raise TimeoutError('Windows UI deadline exceeded')
    return left


def launch(root: Path, tag: str, *, disposable: bool) -> None:
    """CI only: caller supplies the trusted build tag and external DESKTOP_INVENTORY.

    A clean exit after WM_QUIT does not attest tray Quit or Host.close().
    """
    baseline: tuple[Path, bytes] | None = None

    def inventory() -> tuple[Path, bytes]:
        report = Path(os.environ['DESKTOP_INVENTORY'])
        if (not report.is_absolute() or not stat.S_ISREG(report.lstat().st_mode)
                or report.resolve(strict=True).is_relative_to(root)):
            raise LaunchError('Expected external build inventory')
        with report.open('rb') as stream:
            return report, hashlib.file_digest(stream, 'sha256').digest()

    def verify(directory: Path, target: str) -> bool:
        nonlocal baseline
        if baseline is None:
            baseline = inventory()
        elif inventory() != baseline:
            raise LaunchError('Build inventory changed')
        installed.verify(directory, target, tag)
        if inventory() != baseline:
            raise LaunchError('Build inventory changed during verification')
        return True

    desktop: _Desktop
    window: tuple[int, int] | None = None

    def observe(child: Child, ui: ResponsiveUI, deadline: float) -> tuple[int, int] | None:
        _remaining(deadline)
        if child.pid != ui.pid or child.poll() is not None or desktop.image(ui.pid) != ui.executable:
            raise LaunchError('Installed child identity lost')
        candidate = None
        for hwnd in desktop.windows(deadline):
            _remaining(deadline)
            tid, pid = desktop.owner(hwnd)
            if pid == ui.pid and desktop.visible(hwnd):
                if candidate is not None or hwnd in (0, 0xffff) or not tid:
                    raise LaunchError('Ambiguous installed UI')
                candidate = hwnd, tid
        if window is not None and candidate != window:
            raise LaunchError('Welcome identity changed')
        if candidate is not None:
            hwnd, tid = candidate
            if (desktop.owner(hwnd) != (tid, ui.pid) or child.poll() is not None
                    or not desktop.welcome(hwnd) or not desktop.visible(hwnd)
                    or desktop.thread_owner(tid) != ui.pid or desktop.owner(hwnd) != (tid, ui.pid)
                    or child.pid != ui.pid or child.poll() is not None):
                raise LaunchError('Expected live child Welcome dialog')
        return candidate

    def ready(child: Child, exe: Path, seconds: float) -> ResponsiveUI:
        nonlocal desktop, window
        deadline = monotonic() + seconds
        ui = ResponsiveUI(child.pid, exe)
        desktop = _Desktop(handles)
        while (window := observe(child, ui, deadline)) is None:
            sleep(min(0.1, _remaining(deadline)))
        if desktop.ping(window[0], min(1000, int(_remaining(deadline) * 1000))) is not True:
            raise LaunchError('Welcome did not respond')
        observe(child, ui, deadline)
        return ui

    def request_quit(child: Child, ui: ResponsiveUI, seconds: float) -> bool:
        deadline = monotonic() + seconds
        if window is None or observe(child, ui, deadline) != window:
            raise LaunchError('Missing verified Welcome')
        _remaining(deadline)
        return desktop.quit(window[1])

    with ExitStack() as handles:
        installed_launch.supervise(root, 'windows-x64', disposable=disposable, verify=verify,
                                   spawn=subprocess.Popen, ready=ready, request_quit=request_quit,
                                   clock=monotonic)
