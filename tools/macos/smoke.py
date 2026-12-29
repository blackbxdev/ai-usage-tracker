"""python3 -B -m tools.macos.smoke on macOS with Qt and requirements-macos.txt.

Refresh changes the reading; Settings toggles compact mode. Provider actions
only print synthetic destinations. Inspect both appearances and Quit (or 60s).
"""

import os
import sys
from tempfile import TemporaryDirectory

from ai_usage_tracker.config import default_config
from ai_usage_tracker.contracts import MenuLine, Snapshot, StripValue
from ai_usage_tracker.providers.openrouter import ACTIVITY, DASHBOARD


def main() -> int:
    if sys.platform != 'darwin':
        raise SystemExit('macOS graphical session required')
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    from ai_usage_tracker.macos import create_shell

    config = default_config()
    mode = 'full'
    balance = 43

    def refresh() -> None:
        nonlocal balance
        balance -= 1
        shell.render({
            'openrouter': Snapshot(StripValue(f'${balance}', 'Synthetic balance'),
                                   (MenuLine('Today: $1'),), (DASHBOARD, ACTIVITY)),
            'codex': Snapshot(StripValue('74% · 13 cr', 'Weekly')),
            'claude': Snapshot(StripValue('!', 'Disconnected', True)),
        }, config, mode)

    def toggle() -> None:
        nonlocal mode
        mode = 'compact' if mode == 'full' else 'full'
        refresh()

    shell = create_shell(refresh=refresh, settings=toggle, quit=app.quit, open_url=print)
    try:
        refresh()
        toggle()
        toggle()
        QTimer.singleShot(60000, app.quit)
        return app.exec()
    finally:
        shell.close()
        shell.close()


if __name__ == '__main__':
    with TemporaryDirectory() as home:
        os.environ.update(HOME=home, XDG_CONFIG_HOME=home)
        sys.exit(main())
