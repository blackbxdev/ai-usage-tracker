"""Exercise the candidate's desktop stack inside desktop_worker's native loop."""

import sys
import threading
from collections.abc import Callable
from contextlib import ExitStack
from importlib import import_module
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt

from ai_usage_tracker import config
from ai_usage_tracker.contracts import Settings, Snapshot, StripValue
from ai_usage_tracker.paths import config_path
from ai_usage_tracker.portable import Runtime, Services
from ai_usage_tracker.providers.codex import CodexProvider
from ai_usage_tracker.qtapp.dialog import Dialog
from ai_usage_tracker.qtapp.host import Host, Shell


def combined(resources: ExitStack, trigger: Callable[[Shell, str], None], done: Callable[[], None]) -> None:
    """Drive the real menu after each queued Host delivery, never on a sleep."""
    windows = sys.platform == 'win32'
    module = import_module('ai_usage_tracker.windows' if windows else 'ai_usage_tracker.macos')
    services = Services()
    returned: list[str] = []

    def tracked(name: str, callback: Callable[[], None]) -> Callable[[], None]:
        # AppKit can catch callback errors. Require a normal return as well as the UI effect.
        def invoke() -> None:
            callback()
            returned.append(name)
        return invoke

    def factory(*, refresh: Callable[[], None], settings: Callable[[], None],
                quit: Callable[[], None], open_url: Callable[[str], None]) -> Shell:
        shell = module.create_shell(refresh=tracked('refresh', refresh), settings=tracked('settings', settings),
                                    quit=tracked('quit', quit), open_url=open_url)
        shell.services = services
        return shell

    values = iter(('74%', '63%'))

    def sample(settings: Settings) -> Snapshot:
        assert threading.current_thread() is not threading.main_thread()
        return Snapshot(StripValue(next(values), 'Synthetic weekly quota'))

    assert config_path().resolve().is_relative_to(Path.cwd().resolve())
    draft = config.default_config()
    draft['providers']['codex']['enabled'] = True
    config.save_config(draft)
    store = QSettings(str(Path.cwd() / 'mode.ini'), QSettings.Format.IniFormat)
    poll = resources.enter_context(patch.object(CodexProvider, 'poll', side_effect=sample))
    host = Host(sys.platform, factory, store)
    resources.callback(host.close)
    assert host.store is store and isinstance(host.runtime, Runtime) and host.runtime.services is services

    def check_menu(shell, expected: str) -> Callable[[], None]:
        """Retain the rendered native object to check its detachment on quit."""
        if windows:
            tray = shell.icons['single'].tray
            assert tray.isVisible() and not tray.icon().isNull() and tray.contextMenu() == shell.backend.popup
            labels = [action.text() for action in tray.contextMenu().actions()]

            def detached() -> None:
                assert shell.closed and not shell.icons and not tray.isVisible() and tray.contextMenu() is None
        else:
            item = shell.bar.item
            assert item.isVisible() and item.menu() == shell.bar.menu
            assert expected in item.button().attributedTitle().string()
            labels = [row.title() for row in item.menu().itemArray()]

            def detached() -> None:
                assert shell.closed and item.menu() is None and shell.bar.menu.numberOfItems() == 0
        assert any('Codex' in label and expected in label for label in labels)
        return detached

    def delivered() -> None:
        assert threading.current_thread() is threading.main_thread()
        assert host.timer.isActive() and host.dialog is None
        assert poll.call_count in (1, 2)
        expected = '74%' if poll.call_count == 1 else '63%'
        assert host.runtime.views()['codex'].strip.text == expected
        shell = host.shell
        detached = check_menu(shell, expected)

        if poll.call_count == 1:
            print('render')
            trigger(shell, 'Open Settings' if windows else 'Settings…')
            dialog = host.dialog
            assert returned == ['settings'] and isinstance(dialog, Dialog)
            assert dialog.isVisible() and dialog.windowTitle() == 'AI Usage Tracker Settings'
            dialog.reject()
            assert host.dialog is None and not dialog.isVisible()
            print('settings')
            trigger(shell, 'Refresh Now')
            assert returned == ['settings', 'refresh']
            return

        print('refresh')
        trigger(shell, 'Quit' if windows else 'Quit AI Usage Tracker')
        assert returned == ['settings', 'refresh', 'quit']
        print('quit')
        assert host.closed and host.runtime.closed and not host.timer.isActive()
        detached()
        print('teardown')
        done()

    host.ready.connect(delivered, Qt.ConnectionType.QueuedConnection)
    host.start()
