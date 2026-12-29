"""Per-user Windows services. Import native bindings only when requested."""
import os
import re
import sys
from pathlib import PureWindowsPath
from typing import Final

from ..credentials import _validated
from ..portable import ServiceUnavailable
from ..providers.openrouter import DASHBOARD

TARGET: Final = 'blackbxdev/AI Usage Tracker/OpenRouter'
RUN: Final = r'Software\Microsoft\Windows\CurrentVersion\Run'
NAME: Final = 'blackbxdev AI Usage Tracker'


def load_key() -> str:
    try:
        import pywintypes
        import win32cred
    except ImportError:
        raise ServiceUnavailable('Credential Manager bindings unavailable') from None

    try:
        record = win32cred.CredRead(TARGET, win32cred.CRED_TYPE_GENERIC, 0)
        return _validated(record['CredentialBlob'].decode('utf-16-le'))
    except (pywintypes.error, UnicodeError, KeyError, AttributeError):
        raise ServiceUnavailable('Cannot read OpenRouter key from Credential Manager') from None


def save_key(value: str) -> None:
    try:
        import pywintypes
        import win32cred
    except ImportError:
        raise ServiceUnavailable('Credential Manager bindings unavailable') from None

    try:
        win32cred.CredWrite({
            'Type': win32cred.CRED_TYPE_GENERIC, 'TargetName': TARGET,
            'UserName': 'OpenRouter', 'CredentialBlob': _validated(value).encode('utf-16-le'),
            'Persist': win32cred.CRED_PERSIST_LOCAL_MACHINE,
        }, 0)
    except pywintypes.error:
        raise ServiceUnavailable('Cannot save OpenRouter key in Credential Manager') from None


def set_login(enabled: bool) -> None:
    """Only remove our own exact command, including during Runtime.apply rollback."""
    import winreg

    exe = PureWindowsPath(sys.executable)
    if not exe.is_absolute() or '"' in str(exe):
        raise ServiceUnavailable('Invalid login executable')
    command = f'"{exe}"'
    if not getattr(sys, 'frozen', False):
        command += ' -P -m ai_usage_tracker.qtapp'
    if enabled and len(command.encode('utf-16-le')) >= 520:
        raise ServiceUnavailable('Login command is too long')
    access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN, 0, access)
    except FileNotFoundError:
        if not enabled:
            return
        key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, access)
    with key:
        try:
            current = winreg.QueryValueEx(key, NAME)
        except FileNotFoundError:
            if enabled:
                winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, command)
            return
        if current != (command, winreg.REG_SZ):
            if enabled:
                raise ServiceUnavailable('Login entry belongs to another installation')
            return
        if not enabled:
            winreg.DeleteValue(key, NAME)


def open_url(url: str) -> None:
    if url != DASHBOARD.url and not re.fullmatch(
            r'https://openrouter\.ai/workspaces/[A-Za-z0-9_-]{1,128}/activity\?date_preset=today'
            r'&start_date=[0-9ATZ%.-]+&end_date=[0-9ATZ%.-]+', url):
        raise ServiceUnavailable('Unsupported provider URL')
    try:
        os.startfile(url)
    except OSError:
        raise ServiceUnavailable('Cannot open provider URL') from None
