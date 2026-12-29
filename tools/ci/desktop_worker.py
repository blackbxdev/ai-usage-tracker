import sys
import threading
import traceback
from collections.abc import Callable
from contextlib import ExitStack
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

WINDOWS = sys.platform == 'win32'
MODES = ('single', 'providers') if WINDOWS else ('full', 'compact')


def backend() -> None:
    if WINDOWS:
        import win32gui

        if not win32gui.FindWindow('Shell_TrayWnd', None):
            raise RuntimeError('Unavailable Windows Explorer tray')
        menu = QMenu()
        action = menu.addAction('Probe')
        invoked = Mock()
        action.triggered.connect(invoked)
        image = QPixmap(16, 16)
        image.fill()
        tray = QSystemTrayIcon(QIcon(image))
        tray.setContextMenu(menu)
        tray.show()
        try:
            assert tray.isVisible() and tray.contextMenu() == menu
            action.trigger()
            invoked.assert_called_once()
        finally:
            tray.hide()
    else:
        from AppKit import NSStatusBar, NSVariableStatusItemLength

        bar = NSStatusBar.systemStatusBar()
        item = bar.statusItemWithLength_(NSVariableStatusItemLength)
        if item is None:
            raise RuntimeError('Unavailable AppKit status bar')
        try:
            item.button().setTitle_('Probe')
            assert item.isVisible() and item.button().title() == 'Probe'
        finally:
            bar.removeStatusItem_(item)
    QApplication.quit()


def qt_host(done: Callable[[], None]) -> None:
    from ai_usage_tracker.contracts import Snapshot, StripValue
    from ai_usage_tracker.portable import Services
    from ai_usage_tracker.providers.codex import CodexProvider
    from ai_usage_tracker.qtapp.host import Host

    shell = Mock(services=Services())
    factory = Mock(return_value=shell)
    store = QSettings(str(Path.cwd() / 'mode.ini'), QSettings.Format.IniFormat)
    def sample(settings) -> Snapshot:
        assert threading.current_thread() is not threading.main_thread()
        return Snapshot(StripValue('74%', 'Synthetic'))

    patch.object(CodexProvider, 'poll', side_effect=sample).start()
    host = Host(sys.platform, factory, store)
    assert host.store is store and host.runtime.first_launch
    callbacks = factory.call_args.kwargs
    assert not any(p['enabled'] for p in host.runtime.current['providers'].values())
    host.start()
    assert host.timer.isActive() and host.dialog.isVisible()
    assert shell.render.call_args.args[2] == MODES[0]
    host.dialog.reject()
    callbacks['settings']()
    assert host.dialog.isVisible()
    host.dialog.mode.setCurrentIndex(1)
    host.dialog.save()
    assert host.dialog is None and store.value('displayMode') == MODES[1]
    assert shell.render.call_args.args[2] == MODES[1]
    deliveries = 0

    def delivered() -> None:
        nonlocal deliveries
        assert threading.current_thread() is threading.main_thread()
        views, _, mode = shell.render.call_args.args
        assert mode == MODES[1] and views['codex'].strip.text == '74%'
        deliveries += 1
        if deliveries == 1:
            callbacks['refresh']()
            return
        assert deliveries == 2
        callbacks['quit']()
        assert host.runtime.closed and not host.timer.isActive()
        host.close()
        shell.close.assert_called_once()
        done()

    host.ready.connect(delivered, Qt.ConnectionType.QueuedConnection)
    draft = host.runtime.current
    draft['providers']['codex']['enabled'] = True
    host.apply(draft, MODES[1])


def trigger(shell, label: str) -> None:
    if WINDOWS:
        action, = [a for a in shell.backend.popup.actions() if a.text() == label]
        assert action.isEnabled()
        action.trigger()
    else:
        menu = shell.bar.menu
        index = menu.indexOfItemWithTitle_(label)
        assert index >= 0 and menu.itemAtIndex_(index).isEnabled()
        menu.performActionForItemAtIndex_(index)


def native_shell(name: str) -> None:
    from ai_usage_tracker.config import default_config
    from ai_usage_tracker.contracts import Snapshot, StripValue
    from ai_usage_tracker.portable import Services
    from ai_usage_tracker.providers.openrouter import DASHBOARD

    settings, refresh, opened, quit_app = Mock(), Mock(), Mock(), Mock(side_effect=QApplication.quit)
    module = import_module(f'ai_usage_tracker.{name}')
    shell = module.create_shell(refresh=lambda: refresh(), settings=lambda: settings(),
                                quit=lambda: quit_app(), open_url=opened)
    config = default_config()
    for key in ('openrouter', 'codex'):
        config['providers'][key]['enabled'] = True

    def render(balance: str) -> None:
        views = {'openrouter': Snapshot(StripValue(balance, 'Balance'), links=(DASHBOARD,)),
                 'codex': Snapshot(StripValue('74%', 'Weekly'))}
        shell.render(views, config, mode)

    try:
        assert isinstance(shell.services, Services)
        refresh.side_effect = lambda: render('$41')
        for mode in MODES:
            render('$42')
            for balance in ('$42', '$41'):
                if WINDOWS:
                    expected = {'single'} if mode == 'single' else {'openrouter', 'codex'}
                    assert set(shell.icons) == expected
                    for icon in shell.icons.values():
                        assert icon.tray.isVisible() and not icon.tray.icon().isNull()
                        assert icon.tray.contextMenu() == shell.backend.popup
                    labels = [a.text() for a in shell.backend.popup.actions()]
                else:
                    item = shell.bar.item
                    assert item.isVisible() and item.menu() == shell.bar.menu
                    title = item.button().attributedTitle().string()
                    assert balance in title and ('74%' in title) == (mode == 'full')
                    labels = [row.title() for row in item.menu().itemArray()]
                assert any(balance in label for label in labels)
                assert any('74%' in label for label in labels)
                if balance == '$42':
                    trigger(shell, 'Refresh Now')
                    refresh.assert_called_once_with()
                    refresh.reset_mock()
            trigger(shell, DASHBOARD.label)
            opened.assert_called_once_with(DASHBOARD.url)
            opened.reset_mock()
            trigger(shell, 'Open Settings' if WINDOWS else 'Settings…')
            settings.assert_called_once_with()
            settings.reset_mock()
        trigger(shell, 'Quit' if WINDOWS else 'Quit AI Usage Tracker')
        quit_app.assert_called_once_with()
    finally:
        shell.close()
        shell.close()
    assert shell.closed
    assert not shell.icons if WINDOWS else shell.bar.menu.numberOfItems() == 0


def main(phase: str) -> None:
    if not __debug__ or not Path.home().samefile(Path.cwd()):
        raise RuntimeError('Use the isolated desktop supervisor with assertions enabled')
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    app = QApplication(['desktop-smoke'])
    app.setQuitOnLastWindowClosed(False)
    completed = False
    failed = False

    def fail(kind, error, tb) -> None:
        nonlocal failed
        failed = True
        traceback.print_exception(kind, error, tb)
        app.exit(1)

    sys.excepthook = fail
    sys.unraisablehook = lambda args: fail(args.exc_type, args.exc_value, args.exc_traceback)
    threading.excepthook = lambda args: fail(args.exc_type, args.exc_value, args.exc_traceback)

    def done() -> None:
        nonlocal completed
        completed = True

    def exercise() -> None:
        if app.platformName() != ('windows' if WINDOWS else 'cocoa') or not app.primaryScreen():
            raise RuntimeError('Native desktop unavailable')
        if phase != 'qtapp' and not QSystemTrayIcon.isSystemTrayAvailable():
            raise RuntimeError('Native tray unavailable')
        if phase == 'backend':
            backend()
        elif phase == 'qtapp':
            qt_host(done)
            return
        elif phase == 'combined':
            from tools.ci.desktop_combined import combined

            combined(resources, trigger, done)
            return
        elif phase == ('windows' if WINDOWS else 'macos'):
            native_shell(phase)
        else:
            raise RuntimeError('Unexpected smoke phase')
        done()

    QTimer.singleShot(0, exercise)
    QTimer.singleShot(15000, lambda: app.exit(2))
    with ExitStack() as resources:
        status = app.exec()
    if status or failed or not completed:
        raise RuntimeError(f'{phase} failed, exited early or timed out ({status})')
    print('completed', phase)


if __name__ == '__main__':
    main(sys.argv[1])
