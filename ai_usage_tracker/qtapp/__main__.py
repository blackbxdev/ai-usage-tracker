import sys


def main() -> int:
    if sys.platform not in ('win32', 'darwin'):
        raise SystemExit('The Qt host requires Windows or macOS. On Linux use python -m ai_usage_tracker.')
    from PySide6.QtWidgets import QApplication, QMessageBox

    app = QApplication([sys.argv[0]])
    app.setApplicationName('AI Usage Tracker')
    app.setQuitOnLastWindowClosed(False)
    from .host import Host

    try:
        if sys.platform == 'win32':
            from .. import windows as native
        else:
            from .. import macos as native
        host = Host(sys.platform, native.create_shell)
    except (ImportError, RuntimeError, OSError, ValueError):
        QMessageBox.critical(None, app.applicationName(), 'Cannot load desktop integration or settings.')
        return 1
    app.aboutToQuit.connect(host.close)
    try:
        host.start()
        return app.exec()
    finally:
        host.close()


if __name__ == '__main__':
    sys.exit(main())
