"""CI-only first script: instrument the following real launcher in the same frozen interpreter."""

import faulthandler
import os
import sys
import threading
import traceback
from collections.abc import Callable
from importlib import import_module
from pathlib import Path
from types import TracebackType
from zoneinfo import ZoneInfo

home = Path(os.environ['FREEZE_SMOKE_HOME']).resolve(strict=True)
if not getattr(sys, 'frozen', False) or home != Path.home().resolve():
    raise RuntimeError('Expected fresh isolated frozen launch')
log = (home / 'frozen.log').open('x', encoding='utf-8', buffering=1)


def stage(message: str) -> None:
    print(message[:4096], file=log, flush=True)


def fail(kind: type[BaseException] | None, error: BaseException | None, tb: TracebackType | None) -> None:
    try:
        failure = error if error is not None else RuntimeError(str(kind))
        stage(''.join(traceback.format_exception(type(failure), failure, tb, limit=-12))[-4096:])
    finally:
        os._exit(1)


def critical(*_args) -> None:
    error = sys.exception() or RuntimeError('Unexpected critical dialog')
    fail(type(error), error, error.__traceback__)


sys.excepthook = fail
sys.unraisablehook = lambda args: fail(args.exc_type, args.exc_value, args.exc_traceback)
threading.excepthook = lambda args: fail(args.exc_type, args.exc_value, args.exc_traceback)
faulthandler.dump_traceback_later(30, file=log)
stage('import Qt')
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QMessageBox

QMessageBox.critical = staticmethod(critical)
stage('import desktop')
from ai_usage_tracker import config, portable
from ai_usage_tracker.paths import config_path
from ai_usage_tracker.qtapp import host, preview

stage('isolate settings')
if not config_path().resolve().is_relative_to(home):
    raise RuntimeError('Expected isolated config')
draft = config.default_config()
draft['updates']['automatic'] = False
draft['notifications']['enabled'] = False
providers = draft['providers']
if config_path().exists() or any(p['enabled'] for p in (providers['claude'], providers['codex'], providers['openrouter'])):
    raise RuntimeError('Expected new settings with disabled providers')
config.save_config(draft)


class Probe(host.Host):
    def __init__(self, platform: str, factory: Callable[..., host.Shell]) -> None:
        stage('QApplication ready')
        store = QSettings(str(home / 'mode.ini'), QSettings.Format.IniFormat)

        def isolated(**callbacks: Callable[..., None]) -> host.Shell:
            stage('create native shell')
            shell = factory(**callbacks)
            stage('native shell ready')
            shell.services = portable.Services()
            return shell

        super().__init__(platform, isolated, store)

    def start(self) -> None:
        stage('start host')
        if self.runtime.current != draft:
            raise RuntimeError('Expected synthetic settings')
        super().start()
        stage('host rendered')
        if sys.platform == 'darwin':
            QTimer.singleShot(0, self.open_settings)
        else:
            self.open_settings()

    def open_settings(self) -> None:
        stage('open Settings')
        self.settings()
        stage('queue launch checks')
        QTimer.singleShot(0, self.check_launch)

    def check_launch(self) -> None:
        stage('check event loop')
        windows = sys.platform == 'win32'
        if QApplication.platformName() != ('windows' if windows else 'cocoa'):
            raise RuntimeError('Wrong native Qt platform')
        if not self.timer.isActive() or self.dialog is None or not self.dialog.isVisible():
            raise RuntimeError('Settings failed to open')
        for binding in (('win32cred',) if windows else ('AppKit', 'Foundation', 'Security', 'UserNotifications')):
            stage('import ' + binding)
            import_module(binding)
        stage('read timezone and icon')
        ZoneInfo('America/Edmonton')
        if QImage(str(preview.ICONS / 'quota.png')).isNull():
            raise RuntimeError('Bundled icon unavailable')
        stage('quit')
        self.quit()
        (home / 'frozen.ok').write_bytes(b'event-loop')
        stage('marker written')


host.Host = Probe
stage('launch Qt main')
