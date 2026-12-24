import os
import unittest
from unittest.mock import patch

if os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') != '1':
    raise unittest.SkipTest('requires isolated Xvfb')

from ai_usage_tracker.ui.markdown import render_notes
from gi.repository import Gdk, Gio, GLib, Gtk
from tests.test_updates_ui import FakeUpdates, SettingsDialog, default_config

PROJECT = 'https://github.com/blackbxdev/ai-usage-tracker'
GUIDE = PROJECT + '/blob/v2.2.0/README.md'
CHANGES = PROJECT + '/compare/v2.1.2...v2.2.0'


class NotesInteractionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.launch = self.enterContext(patch.object(Gio.AppInfo, 'launch_default_for_uri'))
        self.updates = FakeUpdates()
        self.updates.publish(notes=f'**New** · [Updated guide and screenshots]({GUIDE}) · '
                                   f'[All changes since v2.1.2]({CHANGES})')
        self.dialog = SettingsDialog(dict(default_config()), self.fail, updates=self.updates)
        self.addCleanup(self.dialog.destroy)
        self.dialog.get_content_area().show_all()
        self.dialog.stack.set_visible_child_name('updates')
        self.dialog.show_all()
        self.notes = self.dialog.updates_page.notes
        self.notes.grab_focus()
        self.launch.assert_not_called()

    def key(self, key: int) -> None:
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval = key
        event.set_device(self.notes.get_display().get_default_seat().get_keyboard())
        event.window = self.notes.get_window(Gtk.TextWindowType.TEXT)
        self.notes.emit('key-press-event', event)

    def test_keyboard_navigation_does_not_launch_until_enter(self) -> None:
        self.key(Gdk.KEY_Tab)
        self.launch.assert_not_called()
        self.key(Gdk.KEY_Return)
        self.launch.assert_called_once_with(GUIDE, None)

    def test_primary_click_on_second_label(self) -> None:
        buf = self.notes.get_buffer()
        rect = self.notes.get_iter_location(buf.get_iter_at_offset(buf.get_char_count() - 3))
        for kind in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
            event = Gdk.Event.new(kind)
            event.button = 1
            event.window = self.notes.get_window(Gtk.TextWindowType.TEXT)
            event.set_device(self.notes.get_display().get_default_seat().get_pointer())
            event.x, event.y = self.notes.buffer_to_window_coords(Gtk.TextWindowType.TEXT, rect.x+1, rect.y+2)
            self.notes.event(event)
        self.launch.assert_called_once_with(CHANGES, None)

    def test_replaced_or_unsupported_links_are_inert(self) -> None:
        for url in (GUIDE.replace('https:', 'http:'), GUIDE.replace('github.com', 'github.com.invalid'),
                    GUIDE.replace('github.com', 'user@github.com'), PROJECT + '-other/issues/1',
                    PROJECT + '/../other', PROJECT + '/%2e%2e/other', GUIDE + '?x=1', GUIDE + '\\bad'):
            with self.subTest(url=url):
                self.updates.publish(notes=f'[Guide]({url})')
                self.key(Gdk.KEY_Return)
                self.launch.assert_not_called()

    def test_notes_do_not_force_wide_viewport(self) -> None:
        self.updates.publish(notes='word ' * 100)
        for size in ((980, 790), (720, 620)):
            self.dialog.resize(*size)
            loop = GLib.MainLoop()
            GLib.timeout_add(250, loop.quit)
            loop.run()
            self.assertEqual(self.dialog.get_size(), size)
            x, _ = self.notes.translate_coordinates(self.dialog, 0, 0)
            self.assertLess(x + self.notes.get_allocated_width(), size[0])


class ReleaseNotesTests(unittest.TestCase):
    def test_multiple_links_in_formatted_text(self) -> None:
        source = '- **[Guide](https://github.com/example/guide)** · [A & <b>B</b>](https://github.com/example/diff)'
        buf = render_notes(source)
        self.assertEqual(buf.get_text(*buf.get_bounds(), True), '• Guide · A & <b>B</b>')
        self.assertTrue(buf.get_iter_at_offset(2).has_tag(buf.get_tag_table().lookup('strong')))

    def test_code_is_literal(self) -> None:
        link = '[Guide](https://github.com/example/guide)'
        buf = render_notes(f'`{link}` {link}\n```md\n{link}\n```')
        self.assertEqual(buf.get_text(*buf.get_bounds(), True), f'{link} Guide\n{link}')

    def test_unsupported_or_incomplete_links_stay_literal(self) -> None:
        for source in ('[bad](https://)', '[bad](https:///path)', '[bad](https://example.org/a b)',
                       '[bad](https://example.org', '[](https://example.org)', '![image](https://example.org)',
                       '[local](file:///tmp/x)', '[run](javascript:alert(1))'):
            with self.subTest(source=source):
                buf = render_notes(source)
                self.assertEqual(buf.get_text(*buf.get_bounds(), True), source)
