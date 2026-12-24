import os
import unittest
from collections.abc import Callable
from unittest.mock import patch

if os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') != '1':
    raise unittest.SkipTest('requires isolated Xvfb')

from ai_usage_tracker.config import default_config
from ai_usage_tracker.ui import SettingsDialog
from ai_usage_tracker.ui.indicator import Actions, Indicator
from ai_usage_tracker.ui.updates import InstallState, UpdateSnapshot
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


class FakeInstaller:
    def __init__(self) -> None:
        self.state = InstallState(target='v1.2.0')
        self.calls: list[str] = []
        self.callbacks: list[Callable[[], None]] = []
        self.accept = True

    def snapshot(self) -> InstallState:
        return self.state

    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]:
        self.callbacks.append(callback)
        return lambda: self.callbacks.remove(callback)

    def publish(self, state: InstallState) -> None:
        self.state = state
        for callback in self.callbacks.copy():
            callback()

    def start(self, tag: str) -> bool:
        self.calls.append(tag)
        if self.accept:
            self.publish(InstallState(busy=True, message='Verifying…'))
        return self.accept

    def setup(self, tag: str) -> bool:
        return self.start('setup ' + tag)


class InstallerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = FakeUpdates()
        self.controller.publish(status='available', latest='v1.2.0', available=True)
        self.installer = FakeInstaller()
        self.dialog = SettingsDialog(dict(default_config()), self.fail, updates=self.controller, installer=self.installer)
        self.addCleanup(self.dialog.destroy)
        self.dialog.show_all()
        self.dialog.stack.set_visible_child_name('updates')
        self.page = self.dialog.updates_page

    def open_prompt(self) -> Gtk.MessageDialog:
        self.page.install.clicked()
        prompt = self.page.confirmation
        assert prompt is not None
        return prompt

    def test_cancel(self) -> None:
        prompt = self.open_prompt()
        self.assertIn('1.1.0', prompt.props.text)
        self.assertIn('v1.2.0', prompt.props.text)
        prompt.response(Gtk.ResponseType.CANCEL)
        self.assertFalse(self.installer.calls)

    def test_guided_setup_sizes_cancel_and_confirm(self) -> None:
        from gi.repository import GLib
        self.controller.publish(installed='2.3.0', latest='v2.4.0-beta.10', channel='beta', commit='a' * 40)
        self.installer.publish(InstallState(setup='v2.3.0', message='Set up recovery before installing Beta.'))
        for width, height in ((720, 620), (980, 790)):
            self.dialog.resize(width, height)
            loop = GLib.MainLoop()
            GLib.timeout_add(150, loop.quit)
            loop.run()
            self.assertEqual(tuple(self.dialog.get_size()), (width, height))
            button = self.page.setup
            self.assertTrue(button.get_mapped())
            x, y = button.translate_coordinates(self.dialog, 0, 0)
            self.assertTrue(0 <= x <= width - button.get_allocated_width())
            self.assertTrue(0 <= y <= height - button.get_allocated_height())
            button.clicked()
            self.assertIn('Stable v2.3.0', self.page.confirmation.props.text)
            self.page.confirmation.response(Gtk.ResponseType.CANCEL)
            self.assertFalse(self.installer.calls)
        button.clicked()
        self.page.confirmation.response(Gtk.ResponseType.ACCEPT)
        self.assertEqual(self.installer.calls, ['setup v2.3.0'])
        self.assertFalse(button.get_visible())

    def test_beta_prompt_pins_commit(self) -> None:
        tag = 'v1.2.0-beta.10'
        self.controller.publish(channel='beta', latest=tag, commit='a' * 40)
        self.installer.publish(InstallState(target=tag))
        prompt = self.open_prompt()
        self.assertIn('a' * 40, prompt.props.secondary_text)
        self.controller.publish(commit='b' * 40)
        self.assertIsNone(self.page.confirmation)
        self.assertFalse(self.installer.calls)
        self.open_prompt().response(Gtk.ResponseType.ACCEPT)
        self.assertEqual(self.installer.calls, [tag])

    def test_offline_restore_prompt(self) -> None:
        self.controller.publish(installed='1.2.0-beta.10', status='offline', available=False, can_check=False)
        self.installer.publish(InstallState(restore='v1.1.0'))
        self.page.restore.clicked()
        self.assertFalse(self.installer.calls)
        assert self.page.confirmation is not None
        self.page.confirmation.response(Gtk.ResponseType.ACCEPT)
        self.assertEqual(self.installer.calls, ['v1.1.0'])

    def test_changed_target_invalidates_prompt(self) -> None:
        self.open_prompt()
        self.controller.publish(latest='v1.3.0')
        self.assertIsNone(self.page.confirmation)
        self.assertFalse(self.page.install.get_visible())
        self.assertIn('manual', self.page.progress.get_text())
        self.assertFalse(self.installer.calls)

    def test_confirmation_rechecks_availability(self) -> None:
        prompt = self.open_prompt()
        self.installer.state = InstallState(busy=True)
        prompt.response(Gtk.ResponseType.ACCEPT)
        self.assertFalse(self.installer.calls)

    def test_only_newer_stable_targets(self) -> None:
        for tag in ('v1.1.0', 'v1.0.9', 'v1.3.0-alpha', 'v01.2.0'):
            self.controller.publish(latest=tag)
            self.installer.publish(InstallState(target=tag))
            self.assertFalse(self.page.install.get_visible())

    def test_progress_history_and_cleanup(self) -> None:
        self.open_prompt().response(Gtk.ResponseType.ACCEPT)
        self.page.install.clicked()
        self.assertIsNone(self.page.confirmation)
        self.assertEqual(self.installer.calls, ['v1.2.0'])
        self.assertFalse(self.page.check.get_sensitive())
        self.assertIn('Verifying', self.page.progress.get_text())
        self.installer.publish(InstallState(history=('v1.2.0 rolled back',)))
        self.assertTrue(self.page.details.get_visible())
        self.assertIn('rolled back', self.page.history.get_text())
        self.dialog.destroy()
        self.assertFalse(self.installer.callbacks)

    def test_refusal_shows_manual_steps(self) -> None:
        self.installer.accept = False
        self.open_prompt().response(Gtk.ResponseType.ACCEPT)
        self.assertIn('manual', self.page.progress.get_text())


class UpdatesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = FakeUpdates()
        self.saved = []
        self.config = default_config()
        self.config['general'].update(timezone='UTC', time_format='24h')
        # Supply the runtime wave's defaults only on the pre-integration base.
        if 'updates' not in self.config:
            self.enterContext(patch('ai_usage_tracker.config.default_config', side_effect=lambda: {
                **default_config(), 'updates': dict(automatic=True, notify=True, interval_hours=24)}))
        self.dialog = SettingsDialog(dict(self.config), self.saved.append, updates=self.controller)
        self.addCleanup(self.dialog.destroy)
        self.dialog.show_all()
        self.page = self.dialog.updates_page

    def test_updates_layout_survives_show_all(self) -> None:
        self.dialog.stack.set_visible_child_name('updates')
        self.dialog.show_all()
        self.assertFalse(self.dialog.preview.get_parent().get_visible())
        for button in (self.page.view, self.page.skip, self.page.remind, self.page.install):
            self.assertFalse(button.get_visible())
        self.assertGreaterEqual(self.page.notes.get_parent().get_min_content_height(), 220)
        self.dialog.stack.set_visible_child_name('appearance')
        self.assertTrue(self.dialog.preview.get_parent().get_visible())

    def test_markdown_is_native_text(self) -> None:
        literal = '<img src="https://example.invalid"> ![x](file:///tmp/x)'
        self.controller.publish(notes='## Changes\n- **Fix** _now_ `x`\n1. Test\n```sh\n**raw**\n```\n' + literal)
        buf = self.page.notes.get_buffer()
        text = buf.get_text(*buf.get_bounds(), True)
        self.assertEqual(text, 'Changes\n• Fix now x\n1. Test\n**raw**\n' + literal)
        for word, tag in [('Changes', 'heading'), ('Fix', 'strong'), ('now', 'emphasis'),
                          ('x\n', 'code'), ('Test', 'list'), ('**raw**', 'code')]:
            tags = buf.get_iter_at_offset(text.index(word)).get_tags()
            self.assertIn(tag, [t.props.name for t in tags])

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
        self.assertIn('Retry at Jan 1 Thu 01:00.', self.page.status.get_text())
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
        self.assertEqual(self.saved[0]['updates'], dict(automatic=False, notify=False, interval_hours=48,
                                                       channel='stable', beta_hours=1))
        self.assertFalse(self.controller.calls)

    def test_beta_warning_with_stable_result(self) -> None:
        self.controller.publish(channel='beta', beta_unavailable=True, latest='v2.3.0', status='available', available=True)
        self.assertIn('Beta unavailable', self.page.status.get_text())
        self.assertIn('v2.3.0 is available', self.page.status.get_text())
        self.assertIn('stable', self.page.versions.get_text())

    def test_beta_opt_in(self) -> None:
        self.dialog.fields['updates.channel'].set_active_id('beta')
        self.dialog.fields['updates.beta_hours'].set_active_id('6')
        self.dialog.response(Gtk.ResponseType.OK)
        self.assertEqual(self.saved[0]['updates'], dict(automatic=True, notify=True, interval_hours=24,
                                                       channel='beta', beta_hours=6))
        self.assertFalse(self.controller.calls)

    def test_offline_then_current(self) -> None:
        self.controller.publish(status='offline', last_checked=0)
        self.assertIn('Offline', self.page.status.get_text())
        self.assertIn('Jan 1 Thu 00:00', self.page.checked.get_text())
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
