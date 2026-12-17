import os
import unittest
from collections.abc import Callable
from unittest.mock import patch

if os.environ.get('BURNSTRIP_TEST_XVFB') != '1':
    raise unittest.SkipTest('requires isolated Xvfb')

from burnstrip.config import default_config
from burnstrip.ui import SettingsDialog
from burnstrip.ui.indicator import Actions, Indicator
from burnstrip.ui.updates import UpdateSnapshot
from gi.repository import Gtk
from tests.test_indicator_panel import Panel


class FakeUpdates:
    def __init__(self) -> None:
        self.callbacks: list[Callable[[], None]] = []
        self.calls: list[str] = []
        self.state = UpdateSnapshot(installed='1.1.0', latest=None, last_checked=None, notes='',
                                    status='idle', available=False, url=None, can_check=True, retry_at=None,
                                    can_remind=False)

    def snapshot(self) -> UpdateSnapshot:
        return self.state.copy()

    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]:
        self.callbacks.append(callback)
        return lambda: self.callbacks.remove(callback)

    def publish(self, **changes) -> None:
        self.state.update(**changes)
        for callback in self.callbacks.copy():
            callback()

    def check_now(self) -> None:
        self.calls.append('check')
        self.publish(status='busy')

    def view_release(self) -> None:
        self.calls.append('view')

    def skip(self) -> None:
        self.calls.append('skip')
        self.publish(available=False, status='skipped')

    def remind_later(self) -> None:
        self.calls.append('remind')
        self.publish(available=False, status='deferred', can_remind=False)


class UpdatesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = FakeUpdates()
        self.saved = []
        self.config = default_config()
        self.config['general'].update(timezone='UTC', time_format='24h')
        # Supply the runtime wave's defaults only on the pre-integration base.
        if 'updates' not in self.config:
            self.enterContext(patch('burnstrip.config.default_config', side_effect=lambda: {
                **default_config(), 'updates': dict(automatic=True, notify=True, interval_hours=24)}))
        self.dialog = SettingsDialog(dict(self.config), self.saved.append, updates=self.controller)
        self.addCleanup(self.dialog.destroy)
        self.dialog.show_all()
        self.page = self.dialog.updates_page

    def test_manual_check_with_automatic_off(self) -> None:
        self.assertIn('Never', self.page.checked.get_text())
        self.assertFalse(self.page.view.get_sensitive())
        self.dialog.fields['updates.automatic'].set_active(False)
        self.assertTrue(self.page.check.get_sensitive())
        self.page.check.clicked()
        self.assertFalse(self.page.check.get_sensitive())
        self.assertIn('Checking', self.page.status.get_text())
        self.assertEqual(self.controller.calls, ['check'])
        self.dialog.response(Gtk.ResponseType.CANCEL)
        self.assertFalse(self.saved)
        self.assertFalse(self.controller.callbacks)

    def test_cooldown_tracks_controller_changes(self) -> None:
        self.controller.publish(status='offline', can_check=False, retry_at=3600)
        self.assertFalse(self.page.check.get_sensitive())
        self.assertIn('Offline', self.page.status.get_text())
        self.assertIn('Retry at 1970-01-01 01:00', self.page.status.get_text())
        self.page.check.clicked()
        self.assertFalse(self.controller.calls)
        self.controller.publish(can_check=True, retry_at=None)
        self.assertTrue(self.page.check.get_sensitive())
        self.assertNotIn('Retry', self.page.status.get_text())
        self.page.check.clicked()
        self.assertEqual(self.controller.calls, ['check'])

    def test_cooldown_without_retry_time(self) -> None:
        self.controller.publish(status='error', can_check=False, retry_at=None)
        self.assertFalse(self.page.check.get_sensitive())
        self.assertIn('Retry later', self.page.status.get_text())

    def test_save_preferences(self) -> None:
        fields = self.dialog.fields
        self.assertEqual(fields['updates.interval_hours'].get_active_id(), '24')
        self.assertTrue(fields['updates.notify'].get_active())
        fields['updates.automatic'].set_active(False)
        fields['updates.notify'].set_active(False)
        fields['updates.interval_hours'].set_active_id('48')
        self.dialog.response(Gtk.ResponseType.OK)
        self.assertEqual(self.saved[0]['updates'], dict(automatic=False, notify=False, interval_hours=48))
        self.assertFalse(self.controller.calls)

    def test_offline_then_current(self) -> None:
        self.controller.publish(status='offline', last_checked=0)
        self.assertIn('Offline', self.page.status.get_text())
        self.assertIn('1970-01-01 00:00', self.page.checked.get_text())
        self.assertTrue(self.page.check.get_sensitive())
        self.controller.publish(status='current', latest='v1.1.0')
        self.assertIn('up to date', self.page.status.get_text())
        self.assertFalse(self.page.skip.get_sensitive())
        self.assertFalse(self.page.remind.get_sensitive())

    def test_available_plain_notes_and_actions(self) -> None:
        notes = '<b>Fix</b> & [link](file:///example)'
        self.controller.publish(status='available', available=True, latest='v1.1.1', can_remind=True,
                                notes=notes, url='https://example.invalid/release')
        self.assertIn('1.1.0', self.page.versions.get_text())
        self.assertIn('v1.1.1', self.page.versions.get_text())
        buffer = self.page.notes.get_buffer()
        self.assertEqual(buffer.get_text(*buffer.get_bounds(), True), notes)
        self.assertFalse(self.page.notes.get_editable())
        self.assertTrue(self.page.view.get_sensitive())
        self.page.view.clicked()
        self.assertTrue(self.page.remind.get_sensitive())
        self.page.remind.clicked()
        self.assertFalse(self.page.remind.get_sensitive())
        self.controller.publish(status='available', available=True, can_remind=False)
        self.assertFalse(self.page.remind.get_sensitive())
        self.assertTrue(self.page.skip.get_sensitive())
        self.assertTrue(self.page.view.get_sensitive())
        self.page.skip.clicked()
        self.assertEqual(self.controller.calls, ['view', 'remind', 'skip'])
        self.assertFalse(self.page.skip.get_sensitive())
        self.assertFalse(self.saved)

    def test_menu_tracks_availability_without_provider_refresh(self) -> None:
        panel = Panel()
        actions = Actions(self.fail, lambda: self.dialog, self.fail, updates=self.controller)
        indicator = Indicator(actions, backend=panel)
        self.addCleanup(indicator.close)
        indicator.update({}, self.config)
        original = set(panel.items())
        self.controller.publish(status='available', available=True, latest='v1.1.1')
        label, = set(panel.items()) - original
        self.assertIn('v1.1.1', label)
        panel.items()[label].activate()
        self.assertEqual(self.dialog.stack.get_visible_child_name(), 'updates')
        self.assertFalse(self.controller.calls)
        indicator.update({}, self.config)
        self.assertIn(label, panel.items())
        self.controller.skip()
        self.assertEqual(set(panel.items()), original)
        indicator.close()
        self.dialog.destroy()
        self.assertFalse(self.controller.callbacks)
