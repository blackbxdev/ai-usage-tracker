import os
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import available_timezones

if os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') != '1':
    raise unittest.SkipTest('Requires isolated Xvfb')

from ai_usage_tracker.config import default_config
from ai_usage_tracker.contracts import StripValue
from ai_usage_tracker.ui import SettingsDialog
from ai_usage_tracker.ui.strip import StripRenderer
from gi.repository import Gdk, GLib, Gtk
from PIL import Image


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=root))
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
            ('blackbxdev/ai-usage-tracker', 'https://github.com/blackbxdev/ai-usage-tracker', 'GitHub repository: blackbxdev/ai-usage-tracker'),
            ('@blackbxdev', 'https://x.com/blackbxdev', 'Author on X: @blackbxdev'),
            ('PolyForm Shield 1.0.0', 'https://polyformproject.org/licenses/shield/1.0.0',
             'License: PolyForm Shield 1.0.0'),
        ])
        self.assertIn('License', labels)
        self.assertIn('Personal and internal business use are allowed.', labels)
        self.assertIn('Using AI Usage Tracker to provide a competing product or service requires separate permission, '
                      'even if you offer it for free. See the license for exceptions.', labels)
        author = buttons['@blackbxdev']
        self.assertTrue(author.get_always_show_image())
        image = author.get_image()
        self.assertTrue(image.get_visible())
        self.assertEqual(image.get_icon_name(), ('external-link-symbolic', Gtk.IconSize.MENU))

    def test_bundled_favicons_match_panel_and_preview_at_16px(self) -> None:
        assets = Path(__file__).resolve().parents[1] / 'assets' / 'providers'
        originals = {
            'openrouter': ('balance.png', '8252deda71b40f2720173b4b398be0f06349b0b8209a2dbf836d86ddf8fdc9ad'),
            'codex': ('quota.png', '6e34702fec5b848a82f7993020f74f86415ba5c3edb518fac993c572bb531c55'),
        }
        renderer = StripRenderer()
        style = default_config()['appearance']
        for key, (name, pixel_digest) in originals.items():
            with self.subTest(provider=key):
                with Image.open(assets / name) as source:
                    rgba = source.convert('RGBA')
                    self.assertEqual(sha256(rgba.tobytes()).hexdigest(), pixel_digest)
                    expected = rgba.resize((16, 16), Image.Resampling.LANCZOS).tobytes()
                strip = renderer.render({key: StripValue('42', 'Sample')}, style)
                self.assertEqual(strip.height, 22)
                self.assertEqual(strip.crop((0, 3, 16, 19)).tobytes(), expected)
                self.assertIsNone(strip.crop((16, 0, 21, 22)).getbbox())
                self.dialog.fields['appearance.order'].set_active_id(key)
                preview = self.dialog.preview.get_pixbuf()
                pixels = preview.get_pixels()
                stride = preview.get_rowstride()
                icon = b''.join(pixels[y * stride:y * stride + 16 * 4] for y in range(3, 19))
                self.assertEqual(icon, expected)
