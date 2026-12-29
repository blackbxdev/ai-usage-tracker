"""Run python -m tools.windows.smoke on a Windows test desktop.

Refresh cycles modes. Check both mouse buttons, tooltips, theme/DPI changes,
Explorer recovery and Quit. No provider, registry, vault or browser access.
"""
import os
import sys
from itertools import cycle
from tempfile import TemporaryDirectory


def main() -> int:
    if sys.platform != 'win32':
        raise SystemExit('Requires a Windows test desktop')
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon
    from ai_usage_tracker.config import default_config
    from ai_usage_tracker.contracts import MenuLine, Snapshot, StripValue
    from ai_usage_tracker.notifications import Alert
    from ai_usage_tracker.providers.openrouter import DASHBOARD
    from ai_usage_tracker.windows import create_shell

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    if not QSystemTrayIcon.isSystemTrayAvailable():
        raise SystemExit('No Windows tray')
    config = default_config()
    for provider in config['providers'].values():
        provider['enabled'] = True
    views = {
        'openrouter': Snapshot(StripValue('$42.75', 'Balance', True), links=(DASHBOARD,)),
        'codex': Snapshot(StripValue('5% · 13 cr', 'Weekly'), (MenuLine('Reset Friday'),)),
        'claude': Snapshot(StripValue('74%', 'Session')),
    }
    modes = cycle(('single', 'providers', 'empty'))

    def refresh() -> None:
        mode = next(modes)
        shell.render({} if mode == 'empty' else views, config, 'providers' if mode == 'empty' else mode)

    shell = create_shell(refresh=refresh, settings=lambda: print('Settings'), quit=app.quit,
                         open_url=lambda url: print('Provider link', url))
    app.aboutToQuit.connect(shell.close)
    try:
        refresh()
        shell.services.notify(Alert('Tray smoke', 'Refresh Now cycles display modes.'))
        return app.exec()
    finally:
        shell.close()


if __name__ == '__main__':
    with TemporaryDirectory() as root:
        os.environ.update(APPDATA=root, LOCALAPPDATA=root, USERPROFILE=root, HOME=root)
        raise SystemExit(main())
