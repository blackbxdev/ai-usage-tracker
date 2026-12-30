"""CI-only first script: instrument the following real launcher in the same frozen interpreter."""

import os
import sys
from collections.abc import Callable
from importlib import import_module
from pathlib import Path
from zoneinfo import ZoneInfo

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from ai_usage_tracker import config, portable
from ai_usage_tracker.paths import config_path
from ai_usage_tracker.qtapp import host, preview

home = Path(os.environ['FREEZE_SMOKE_HOME']).resolve(strict=True)
if not getattr(sys, 'frozen', False) or home != Path.home().resolve() or not config_path().resolve().is_relative_to(home):
    raise RuntimeError('Expected fresh isolated frozen launch')
draft = config.default_config()
draft['updates']['automatic'] = False
draft['notifications']['enabled'] = False
providers = draft['providers']
if config_path().exists() or any(p['enabled'] for p in (providers['claude'], providers['codex'], providers['openrouter'])):
    raise RuntimeError('Expected new settings with disabled providers')
config.save_config(draft)


class Probe(host.Host):
    def __init__(self, platform: str, factory: Callable[..., host.Shell]) -> None:
        store = QSettings(str(home / 'mode.ini'), QSettings.Format.IniFormat)

        def isolated(**callbacks: Callable[..., None]) -> host.Shell:
            shell = factory(**callbacks)
            shell.services = portable.Services()
            return shell

        super().__init__(platform, isolated, store)

    def start(self) -> None:
        if self.runtime.current != draft:
            raise RuntimeError('Expected synthetic settings')
        super().start()
        self.settings()
        QTimer.singleShot(0, self.check_launch)

    def check_launch(self) -> None:
        windows = sys.platform == 'win32'
        if QApplication.platformName() != ('windows' if windows else 'cocoa'):
            raise RuntimeError('Wrong native Qt platform')
        if not self.timer.isActive() or self.dialog is None or not self.dialog.isVisible():
            raise RuntimeError('Settings failed to open')
        for binding in (('win32cred',) if windows else ('AppKit', 'Foundation', 'Security', 'UserNotifications')):
            import_module(binding)
        ZoneInfo('America/Edmonton')
        if QImage(str(preview.ICONS / 'quota.png')).isNull():
            raise RuntimeError('Bundled icon unavailable')
        self.quit()
        (home / 'frozen.ok').write_bytes(b'event-loop')


host.Host = Probe
