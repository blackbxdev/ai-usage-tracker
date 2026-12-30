"""Per-user desktop services. Import the native bridges only on use."""

import sys
from pathlib import Path
from uuid import uuid4

from ..notifications import Alert
from ..portable import Services, ServiceUnavailable
from .login import LABEL, Login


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
    return Services(load_key=load_key, save_key=save_key, set_login=login, change_login=login.change,
                    notify=notify, open_url=open_url)
