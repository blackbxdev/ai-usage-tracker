import os
import unittest
from zoneinfo import available_timezones

if os.environ.get('BURNSTRIP_TEST_XVFB') != '1':
    raise unittest.SkipTest('Requires isolated Xvfb')

from burnstrip.config import default_config
from burnstrip.contracts import StripValue
from burnstrip.ui import SettingsDialog
from burnstrip.ui.strip import StripRenderer
from gi.repository import Gdk, GLib, Gtk
from PIL import Image


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.saved = []
        self.dialog = SettingsDialog(dict(default_config()), self.saved.append)
        self.addCleanup(self.dialog.destroy)
        self.dialog.show_all()
        self.entry = self.dialog.fields['general.timezone']

    def test_dropdown_selection_and_system_default(self) -> None:
        self.assertEqual(self.entry.get_text(), 'system')
        combo = self.entry.get_ancestor(Gtk.ComboBoxText)
        self.assertIsInstance(combo, Gtk.ComboBoxText)
        zones = [row[0] for row in combo.get_model()]
        self.assertEqual(zones, ['system', *sorted(available_timezones())])
        combo.set_active(zones.index('Europe/Paris'))
        self.assertEqual(self.entry.get_text(), 'Europe/Paris')
        combo.set_active(0)
        self.dialog.response(Gtk.ResponseType.OK)
        self.assertEqual(self.saved, [default_config()])

    def press(self, key: int) -> None:
        display = self.entry.get_display()
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval = key
        event.window = self.dialog.get_window()
        event.set_device(display.get_default_seat().get_keyboard())
        event.hardware_keycode = Gdk.Keymap.get_for_display(display).get_entries_for_keyval(key)[1][0].keycode
        Gtk.main_do_event(event)

    def search(self, text: str) -> None:
        self.dialog.present()
        self.entry.grab_focus()
        loop = GLib.MainLoop()
        GLib.idle_add(loop.quit)
        loop.run()
        self.entry.set_text('')
        for char in text:
            self.press(ord(char))
        GLib.timeout_add(400, loop.quit)
        loop.run()

    def test_keyboard_completion_save_and_reopen(self) -> None:
        self.search('w yor')
        self.press(Gdk.KEY_Down)
        self.press(Gdk.KEY_Return)
        self.assertEqual(self.entry.get_text(), 'America/New_York')
        self.dialog.response(Gtk.ResponseType.OK)
        reopened = SettingsDialog(self.saved[0], self.saved.append)
        self.addCleanup(reopened.destroy)
        self.assertEqual(reopened.fields['general.timezone'].get_text(), 'America/New_York')

    def test_mouse_completion(self) -> None:
        self.search('edmon')
        trees = []

        def find_results(widget: Gtk.Widget) -> None:
            if isinstance(widget, Gtk.TreeView):
                trees.append(widget)
            elif isinstance(widget, Gtk.Container):
                widget.foreach(find_results)

        for window in Gtk.Window.list_toplevels():
            if window.get_mapped() and window != self.dialog:
                find_results(window)
        tree, = trees
        event = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
        event.window = tree.get_bin_window()
        event.button = 1
        event.x = event.y = 10
        event.set_device(tree.get_display().get_default_seat().get_pointer())
        tree.event(event)
        self.assertEqual(self.entry.get_text(), 'America/Edmonton')

    def test_about_link_activation_without_browser(self) -> None:
        self.dialog.stack.set_visible_child_name('about')
        page = self.dialog.stack.get_visible_child()
        links = []
        labels = []
        buttons = {}

        def intercept(button: Gtk.LinkButton) -> bool:
            links.append((button.get_label(), button.get_uri(), button.get_accessible().get_name()))
            return True

        def click_links(widget: Gtk.Widget) -> None:
            if isinstance(widget, Gtk.LinkButton):
                buttons[widget.get_label()] = widget
                widget.connect('activate-link', intercept)
                widget.clicked()
            elif isinstance(widget, Gtk.Label):
                labels.append(widget.get_text())
            elif isinstance(widget, Gtk.Container):
                widget.foreach(click_links)

        click_links(page)
        self.assertCountEqual(links, [
            ('blackbxdev/burnstrip', 'https://github.com/blackbxdev/burnstrip', 'GitHub repository: blackbxdev/burnstrip'),
            ('@blackbxdev', 'https://x.com/blackbxdev', 'Author on X: @blackbxdev'),
            ('PolyForm Shield 1.0.0', 'https://polyformproject.org/licenses/shield/1.0.0',
             'License: PolyForm Shield 1.0.0'),
        ])
        self.assertIn('License', labels)
        self.assertIn('Personal and internal business use are allowed.', labels)
        self.assertIn('Using Burnstrip to provide a competing product or service requires separate permission, '
                      'even if you offer it for free. See the license for exceptions.', labels)
        author = buttons['@blackbxdev']
        self.assertTrue(author.get_always_show_image())
        image = author.get_image()
        self.assertTrue(image.get_visible())
        self.assertEqual(image.get_icon_name(), ('external-link-symbolic', Gtk.IconSize.MENU))

    def test_provider_glyphs_render_at_panel_size(self) -> None:
        renderer = StripRenderer()
        style = default_config()['appearance']
        glyphs = []
        for key, name in [('openrouter', 'balance.png'), ('codex', 'quota.png')]:
            with self.subTest(provider=key):
                path = renderer.assets[key]
                self.assertEqual(path.name, name)
                with Image.open(path) as source:
                    self.assertEqual(source.mode, 'RGBA')
                    expected = Image.new('RGBA', (16, 16))
                    expected.alpha_composite(source.resize((16, 16), Image.Resampling.LANCZOS))
                strip = renderer.render({key: StripValue('42', 'Sample')}, style)
                self.assertEqual(strip.height, 22)
                glyph = strip.crop((0, 3, 16, 19))
                self.assertTrue(glyph.getbbox())
                self.assertEqual(glyph.tobytes(), expected.tobytes())
                self.assertIsNone(strip.crop((16, 0, 21, 22)).getbbox())
                glyphs.append(glyph.tobytes())
        self.assertEqual(len(set(glyphs)), 2)
