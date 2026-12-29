import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QEventLoop, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLabel, QPushButton, QScrollArea

from ai_usage_tracker import config, portable
from ai_usage_tracker.paths import config_path
from ai_usage_tracker.qtapp.host import Host


class Widgets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication(['smoke', '-platform', 'offscreen'])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.shots = os.getenv('QT_SMOKE_SHOTS')
        self.enterContext(patch.dict(os.environ, dict.fromkeys(
            ('HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME'), root),
            clear=True))
        self.keys = Mock()
        self.login = Mock()
        self.shell = Mock(services=portable.Services(save_key=self.keys, set_login=self.login))
        self.factory = Mock(return_value=self.shell)
        self.store = QSettings(root + '/mode.ini', QSettings.Format.IniFormat)
        self.host = Host('win32', self.factory, self.store)
        self.addCleanup(self.host.close)
        self.host.start()
        self.welcome = self.host.dialog
        self.assertTrue(self.welcome.isVisible())
        self.callbacks = self.factory.call_args.kwargs

    def settings(self):
        self.welcome.reject()
        self.callbacks['settings']()
        return self.host.dialog

    def test_save_cancel_reopen(self):
        self.welcome.fields['providers.codex.metric'].setCurrentIndex(1)
        self.welcome.buttons.button(QDialogButtonBox.StandardButton.Save).click()
        self.assertFalse(self.host.runtime.first_launch)
        self.callbacks['settings']()
        dialog = self.host.dialog
        self.assertEqual(dialog.fields['providers.codex.metric'].currentData(), 'session')
        dialog.mode.setCurrentIndex(1)
        dialog.fields['general.launch_on_login'].click()
        dialog.fields['notifications.enabled'].click()
        dialog.save()
        self.login.assert_called_once_with(True)
        self.assertEqual(self.store.allKeys(), ['displayMode'])
        self.assertEqual(self.shell.render.call_args.args[2], 'providers')
        self.callbacks['settings']()
        self.host.dialog.mode.setCurrentIndex(0)
        self.host.dialog.fields['notifications.enabled'].click()
        self.host.dialog.reject()
        self.callbacks['settings']()
        self.assertFalse(self.host.dialog.fields['notifications.enabled'].isChecked())
        self.assertEqual(self.host.dialog.mode.currentData(), 'providers')
        self.assertEqual(config.load_config(), self.host.runtime.current)

    def blocked_mode(self) -> Path:
        blocker = Path(self.store.fileName()).with_suffix('.blocked')
        blocker.touch()
        self.host.store = QSettings(str(blocker / 'mode.ini'), QSettings.Format.IniFormat)
        return blocker

    def test_cancel_after_mode_failure(self) -> None:
        blocker = self.blocked_mode()
        dialog = self.settings()
        dialog.fields['notifications.enabled'].click()
        dialog.mode.setCurrentIndex(1)
        dialog.save()
        self.assertTrue(dialog.isVisible())
        self.assertIn('Display mode not saved', dialog.error.text())
        self.assertIn('Other settings saved', dialog.error.text())
        dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel).click()
        blocker.unlink()
        self.host.store.sync()
        self.assertNotEqual(self.host.store.value('displayMode'), 'providers')
        self.callbacks['settings']()
        self.assertEqual(self.host.dialog.mode.currentData(), 'single')
        self.assertFalse(self.host.dialog.fields['notifications.enabled'].isChecked())
        self.assertFalse(config.load_config()['notifications']['enabled'])

    def test_mode_retry_after_storage_recovers(self) -> None:
        blocker = self.blocked_mode()
        dialog = self.settings()
        dialog.fields['general.launch_on_login'].click()
        dialog.fields['providers.openrouter.credential_source'].setCurrentIndex(1)
        dialog.key.setText('synthetic')
        dialog.mode.setCurrentIndex(1)
        save = dialog.buttons.button(QDialogButtonBox.StandardButton.Save)
        with patch.object(self.host.runtime, 'apply', wraps=self.host.runtime.apply) as apply:
            save.click()
            self.assertEqual(self.shell.render.call_args.args[2], 'single')
            blocker.unlink()
            save.click()
            apply.assert_called_once()
        self.keys.assert_called_once()
        self.login.assert_called_once_with(True)
        self.assertIsNone(self.host.dialog)
        self.assertEqual(self.shell.render.call_args.args[2], 'providers')
        self.assertIn('displayMode=providers', (blocker / 'mode.ini').read_text())

    def test_key_and_startup_failures(self):
        dialog = self.settings()
        dialog.fields['providers.openrouter.credential_source'].setCurrentIndex(1)
        dialog.key.setText('synthetic')
        dialog.fields['providers.codex.critical_percent'].setText('99')
        dialog.save()
        self.keys.assert_not_called()
        self.assertTrue(dialog.error.text())
        dialog.fields['providers.codex.critical_percent'].setText('2')
        self.keys.side_effect = OSError('synthetic')
        dialog.save()
        self.assertNotIn('synthetic', dialog.error.text())
        self.assertFalse(config_path().exists())
        self.keys.side_effect = None
        dialog.fields['general.launch_on_login'].click()
        self.login.side_effect = OSError('synthetic')
        dialog.save()
        self.assertIn('Key saved', dialog.error.text())
        self.assertFalse(config_path().exists())
        self.assertEqual(dialog.key.text(), '')
        self.login.side_effect = None
        dialog.save()
        self.assertNotIn('synthetic', config_path().read_text())
        self.assertEqual(self.keys.call_count, 2)

    def wait_for_delivery(self, action):
        loop = QEventLoop()
        self.host.ready.connect(loop.quit, Qt.ConnectionType.QueuedConnection)
        timer = QTimer(loop)
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(3000)
        action()
        loop.exec()
        self.assertTrue(timer.isActive())

    def test_transient_connection(self):
        dialog = self.welcome
        dialog.fields['providers.openrouter.enabled'].click()
        dialog.fields['providers.openrouter.credential_source'].setCurrentIndex(1)
        dialog.key.setText('synthetic')
        button = next(b for b in dialog.findChildren(QPushButton) if 'OpenRouter' in b.accessibleName())
        with patch('ai_usage_tracker.providers.openrouter._usage', side_effect=OSError('synthetic')) as read:
            self.wait_for_delivery(button.click)
            self.assertEqual(read.call_args.args[0], 'synthetic')
        self.assertTrue(any('retry' in item.text() for item in dialog.findChildren(QLabel)))
        self.keys.assert_not_called()
        self.assertFalse(config_path().exists())
        dialog.reject()
        self.assertEqual(dialog.key.text(), '')

    def test_connection_tracks_credentials(self) -> None:
        dialog = self.welcome
        dialog.fields['providers.openrouter.enabled'].click()
        source = dialog.fields['providers.openrouter.credential_source']
        source.setCurrentIndex(1)
        dialog.key.setText('synthetic')
        button = next(b for b in dialog.findChildren(QPushButton) if 'OpenRouter' in b.accessibleName())
        with patch('ai_usage_tracker.qtapp.preferences.probe'):
            self.wait_for_delivery(button.click)
            status = next(item for item in dialog.findChildren(QLabel) if item.text() == 'Connected')
            dialog.key.clear()
            self.assertEqual(status.text(), 'Not tested')
            self.wait_for_delivery(button.click)
            self.assertEqual(status.text(), 'Connected')
            source.setCurrentIndex(0)
            self.assertEqual(status.text(), 'Not tested')

            def change_before_delivery() -> None:
                button.click()
                source.setCurrentIndex(1)
                source.setCurrentIndex(0)

            self.wait_for_delivery(change_before_delivery)
            self.assertEqual(status.text(), 'Not tested')
            self.assertTrue(button.isEnabled())

    def test_refresh_and_shutdown(self):
        workers = []
        renders = []
        self.shell.render.side_effect = lambda *_: renders.append(threading.get_ident())

        def poll(_):
            workers.append(threading.get_ident())
            raise OSError('synthetic')

        self.welcome.fields['providers.codex.enabled'].click()
        with patch('ai_usage_tracker.providers.codex.CodexProvider.poll', side_effect=poll):
            self.wait_for_delivery(self.welcome.save)
            self.wait_for_delivery(self.callbacks['refresh'])
        self.assertEqual(len(workers), 2)
        self.assertNotIn(threading.get_ident(), workers)
        self.assertEqual(set(renders), {threading.get_ident()})
        late = Mock()
        job = self.host.submit(lambda: True, late)
        job.result(timeout=2)
        self.host.close()
        self.host.close()
        self.app.processEvents()
        late.assert_not_called()
        self.shell.close.assert_called_once()
        self.assertTrue(self.host.runtime.closed)
        self.assertFalse(self.host.timer.isActive())

    def test_layout(self):
        self.welcome.reject()
        self.addCleanup(self.app.setPalette, self.app.palette())
        for scheme in ('light', 'dark'):
            palette = self.app.palette()
            if scheme == 'dark':
                for role in ('Window', 'Button', 'Base'):
                    palette.setColor(getattr(QPalette.ColorRole, role), QColor('#212121'))
                for role in ('WindowText', 'ButtonText', 'Text'):
                    palette.setColor(getattr(QPalette.ColorRole, role), QColor('#eeeeee'))
            self.app.setPalette(palette)
            self.callbacks['settings']()
            dialog = self.host.dialog
            assert dialog is not None
            dialog.resize(720, 620)
            dialog.fields['providers.codex.enabled'].click()
            for row in range(dialog.nav.count()):
                dialog.nav.setCurrentRow(row)
                for tab in range(3 if row == 1 else 1):
                    dialog.tabs.setCurrentIndex(tab)
                    self.app.processEvents()
                    self.assertEqual(dialog.size(), QSize(720, 620))
                    self.assertTrue(dialog.rect().contains(dialog.buttons.geometry()))
                    for page in dialog.findChildren(QScrollArea):
                        if page.isVisible():
                            self.assertEqual(page.horizontalScrollBar().maximum(), 0, (row, tab))
                    shot = dialog.grab()
                    self.assertFalse(shot.isNull())
                    if row == tab == 1 and self.shots:
                        self.assertTrue(shot.save(str(Path(self.shots) / f'{scheme}.png')))
            dialog.reject()
        self.assertNotIn('gi', sys.modules)


if __name__ == '__main__':
    unittest.main()
