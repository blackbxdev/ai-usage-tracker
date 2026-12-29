"""Per-user desktop services. Import the native bridges only on use."""

import os
import plistlib
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Final
from uuid import uuid4

from ..notifications import Alert
from ..portable import Services, ServiceUnavailable

LABEL: Final = 'com.blackbxdev.ai-usage-tracker'


def _query():
    import Security as sec

    return {sec.kSecClass: sec.kSecClassGenericPassword,
            sec.kSecAttrService: LABEL, sec.kSecAttrAccount: 'openrouter'}


def load_key() -> str:
    import Security as sec

    status, data = sec.SecItemCopyMatching({**_query(), sec.kSecReturnData: True}, None)
    if status or data is None:
        raise ServiceUnavailable('OpenRouter key unavailable in Keychain')
    try:
        return bytes(data).decode('utf-8')
    except UnicodeError:
        raise ServiceUnavailable('Invalid Keychain data') from None


def save_key(value: str) -> None:
    import Security as sec

    query = _query()
    update = {sec.kSecValueData: value.encode('utf-8')}
    status = sec.SecItemUpdate(query, update)
    if status == sec.errSecItemNotFound:
        status, _ = sec.SecItemAdd({**query, **update}, None)
    if status:
        raise ServiceUnavailable('Cannot save OpenRouter key in Keychain')


@dataclass(frozen=True, slots=True)
class Login:
    """Change the next Aqua login only. Never bootstrap a second running copy."""

    home: Path
    command: tuple[str, ...]
    working_directory: Path | None = None

    @property
    def path(self) -> Path:
        return self.home / 'Library' / 'LaunchAgents' / f'{LABEL}.plist'

    def __call__(self, enabled: bool) -> None:
        job = {'Label': LABEL, 'ProgramArguments': list(self.command),
               'LimitLoadToSessionType': 'Aqua', 'RunAtLoad': True}
        if self.working_directory:
            job['WorkingDirectory'] = str(self.working_directory)
        data = plistlib.dumps(job)
        path = self.path
        if path.parent.is_symlink() or path.is_symlink():
            raise ServiceUnavailable('Unexpected login item link')
        if path.exists():
            if not path.is_file() or path.stat().st_size != len(data) or path.read_bytes() != data:
                raise ServiceUnavailable('Different login item already exists')
            if not enabled:
                path.unlink()
        elif enabled:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Link only after flushing; never overwrite a concurrent installation.
            with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as stream:
                stream.write(data)
                stream.close()
                os.link(stream.name, path)


def open_url(url: str) -> None:
    import AppKit
    from Foundation import NSURL

    # Runtime resolves the current workspace and date before this OS handoff.
    if not url.startswith('https://openrouter.ai/'):
        raise ServiceUnavailable('Unsupported provider URL')
    target = NSURL.URLWithString_(url)
    if target is None or not AppKit.NSWorkspace.sharedWorkspace().openURL_(target):
        raise ServiceUnavailable('Cannot open provider URL')


def notify(alert: Alert) -> None:
    import UserNotifications as un
    from Foundation import NSBundle

    bundle = NSBundle.mainBundle()
    if not bundle.bundleIdentifier() or not bundle.bundlePath().endswith('.app'):
        raise ServiceUnavailable('Notifications require an application bundle')
    center = un.UNUserNotificationCenter.currentNotificationCenter()
    content = un.UNMutableNotificationContent.new()
    content.setTitle_(alert.title)
    content.setBody_(alert.body)
    request = un.UNNotificationRequest.requestWithIdentifier_content_trigger_(
        str(uuid4()), content, None)

    def authorized(granted: bool, error) -> None:
        if granted and error is None:
            center.addNotificationRequest_withCompletionHandler_(request, None)

    center.requestAuthorizationWithOptions_completionHandler_(un.UNAuthorizationOptionAlert, authorized)


def desktop_services() -> Services:
    frozen = getattr(sys, 'frozen', False)
    command = (sys.executable,) if frozen else (sys.executable, '-m', 'ai_usage_tracker.qtapp')
    login = Login(Path.home(), command, None if frozen else Path(__file__).resolve().parents[2])
    return Services(load_key=load_key, save_key=save_key, set_login=login,
                    notify=notify, open_url=open_url)
