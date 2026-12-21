import os
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image

from ai_usage_tracker.config import ConfigError, default_config, load_config, save_config, validate_config
from ai_usage_tracker.paths import config_dir

if os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') == '1':
    from ai_usage_tracker.ui import SettingsDialog
    from ai_usage_tracker.ui.icons import resolve_icon
    from ai_usage_tracker.ui.strip import StripRenderer
    from ai_usage_tracker.contracts import StripValue
    from gi.repository import Gtk


class IconConfigTests(unittest.TestCase):
    def test_old_config_and_bad_paths(self) -> None:
        old = validate_config({'version': 1, 'appearance': {'icon_size': 18}})
        self.assertEqual(old['appearance']['icon_paths'], {'openrouter': None, 'codex': None, 'claude': None})
        for value in ('https://example.invalid/icon.png', '//server/icon.png', 'icon.png',
                      '/bad\0.png', '/x.svg', '/dir/../x.png', 1):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                validate_config({'version': 1, 'appearance': {'icon_paths': {'codex': value}}})


@unittest.skipUnless(os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') == '1', 'Requires isolated Xvfb')
class IconTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=str(self.root)))
        self.local = config_dir() / 'icons' / 'openrouter.png'
        self.local.parent.mkdir(parents=True)
        self.custom = self.root / 'custom icon.PNG'
        Image.new('RGBA', (20, 10), 'red').save(self.custom)
        self.style = default_config()['appearance']

    def panel(self, key='openrouter'):
        return StripRenderer().render({key: StripValue('42', 'Sample')}, self.style)

    def dialog(self):
        dialog = SettingsDialog(dict(load_config()), save_config)
        self.addCleanup(dialog.destroy)
        dialog.show_all()
        dialog.stack.set_visible_child_name('appearance')
        return dialog

    def test_claude_favicon_survives_release_staging(self) -> None:
        from ai_usage_tracker.updates.release import archive
        from ai_usage_tracker.updates.verification import _stage

        files = {str(p): p.read_bytes() for p in Path('assets/providers').glob('*.png')}
        _stage(bytearray(archive(files)), self.root)
        with Image.open(self.root / 'assets/providers/claude.png') as mark:
            self.assertEqual(mark.size, (48, 48))
            self.assertEqual(sha256(mark.tobytes()).hexdigest(),
                             'cba73f1cbb418e4be515c0aa49de68e0047a5426a63d4c048e8140643e2cd448')
            expected = mark.resize((16, 16), Image.Resampling.LANCZOS)
        self.assertEqual(self.panel('claude').crop((0, 3, 16, 19)), expected)

    def test_missing_claude_asset_uses_generic_fallback(self) -> None:
        self.assertEqual(resolve_icon('claude', None, None, 16), resolve_icon('codex', None, None, 16))

    def test_claude_preview_and_panel_restore_default_after_custom_icon(self) -> None:
        config = default_config()
        config['providers']['claude']['enabled'] = True
        save_config(config)
        dialog = self.dialog()
        original = dialog.preview.get_pixbuf().get_pixels()
        panel = self.panel('claude')
        dialog.icons.select('claude', str(self.custom))
        self.assertNotEqual(dialog.preview.get_pixbuf().get_pixels(), original)
        dialog.response(Gtk.ResponseType.OK)
        self.style = load_config()['appearance']
        self.assertEqual(self.panel('claude').getpixel((8, 11)), (255, 0, 0, 255))
        dialog = self.dialog()
        dialog.icons.reset['claude'].clicked()
        self.assertEqual(dialog.preview.get_pixbuf().get_pixels(), original)
        dialog.response(Gtk.ResponseType.OK)
        self.style = load_config()['appearance']
        self.assertEqual(self.panel('claude'), panel)
        self.assertTrue(self.custom.exists())

    def test_priority_and_fallback(self) -> None:
        original = self.panel().tobytes()
        Image.new('RGB', (32, 32), 'blue').save(self.local)
        self.assertEqual(self.panel().getpixel((8, 11)), (0, 0, 255, 255))
        self.style['icon_paths']['openrouter'] = str(self.custom)
        panel = self.panel()
        self.assertEqual(panel.getpixel((8, 11)), (255, 0, 0, 255))
        self.assertEqual(panel.getpixel((8, 3))[3], 0)
        self.custom.unlink()
        self.assertEqual(self.panel().getpixel((8, 11)), (0, 0, 255, 255))
        self.local.write_bytes(b'broken')
        self.assertEqual(self.panel().tobytes(), original)

    def test_unusable_icons_are_ignored(self) -> None:
        original = self.panel().tobytes()
        self.local.symlink_to(self.custom)
        self.assertEqual(self.panel().tobytes(), original)
        self.local.unlink()
        os.mkfifo(self.local)
        self.assertEqual(self.panel().tobytes(), original)
        self.local.unlink()
        Image.new('RGB', (10, 10), 'red').save(self.local, format='JPEG')
        self.assertEqual(self.panel().tobytes(), original)
        Image.new('RGB', (1025, 2), 'red').save(self.local)
        self.assertEqual(self.panel().tobytes(), original)
        self.local.write_bytes(self.custom.read_bytes() + bytes(1024 * 1024))
        self.assertEqual(self.panel().tobytes(), original)

    def test_truncated_animated_and_transparent_png_fall_back(self) -> None:
        original = self.panel().tobytes()
        self.local.write_bytes(self.custom.read_bytes()[:-20])
        self.assertEqual(self.panel().tobytes(), original)
        Image.new('RGBA', (20, 10)).save(self.local)
        self.assertEqual(self.panel().tobytes(), original)
        frames = [Image.new('RGBA', (20, 10), color) for color in ('blue', 'red')]
        frames[0].save(self.local, save_all=True, append_images=frames[1:])
        self.assertEqual(self.panel().tobytes(), original)

    def test_choose_preview_save_reset_and_cancel(self) -> None:
        dialog = self.dialog()
        original = dialog.preview.get_pixbuf().get_pixels()
        dialog.icons.select('openrouter', str(self.custom))
        draft = dialog.preview.get_pixbuf().get_pixels()
        self.assertNotEqual(original, draft)
        dialog.response(Gtk.ResponseType.CANCEL)
        self.assertFalse((config_dir() / 'config.json').exists())
        dialog = self.dialog()
        self.assertEqual(dialog.preview.get_pixbuf().get_pixels(), original)
        dialog.icons.select('openrouter', str(self.custom))
        dialog.response(Gtk.ResponseType.OK)
        self.style = load_config()['appearance']
        self.assertEqual(self.style['icon_paths'], {'openrouter': str(self.custom), 'codex': None, 'claude': None})
        values = {'openrouter': StripValue('$42.75', ''), 'codex': StripValue('74%', '')}
        self.assertEqual(StripRenderer().render(values, self.style).tobytes(), draft)
        dialog = self.dialog()
        dialog.icons.reset['openrouter'].clicked()
        self.assertEqual(dialog.preview.get_pixbuf().get_pixels(), original)
        dialog.response(Gtk.ResponseType.OK)
        self.assertEqual(load_config(), default_config())
        self.assertTrue(self.custom.exists())

    def test_bad_selection_does_not_replace_valid_choice(self) -> None:
        dialog = self.dialog()
        dialog.icons.select('codex', str(self.custom))
        self.local.write_bytes(b'not a png')
        dialog.icons.select('codex', str(self.local))
        self.assertTrue(dialog.icons.error.get_text())
        dialog.response(Gtk.ResponseType.OK)
        self.assertEqual(load_config()['appearance']['icon_paths']['codex'], str(self.custom))
