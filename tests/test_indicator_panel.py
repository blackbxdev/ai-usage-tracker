import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

if os.environ.get('BURNSTRIP_TEST_XVFB') != '1':
    raise unittest.SkipTest('requires isolated Xvfb')

from PIL import Image

from burnstrip.config import default_config
from burnstrip.contracts import LinkAction, MenuLine, Snapshot, StripValue
from burnstrip.ui.indicator import Actions, Indicator
from burnstrip.ui.strip import StripRenderer
from gi.repository import Gtk


class Panel:
    def publish(self, path: Path, description: str, menu: Gtk.Menu) -> None:
        self.path = path
        self.description = description
        self.menu = menu

    def close(self) -> None:
        self.closed = True

    def items(self) -> dict[str, Gtk.MenuItem]:
        return {item.get_label(): item for item in self.menu.get_children() if item.get_label()}


class IndicatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, XDG_CACHE_HOME=str(self.root)))
        self.config = default_config()
        self.calls = []
        self.panel = Panel()
        self.url = 'https://example.invalid/dashboard'
        actions = Actions(lambda: self.calls.append('refresh'), lambda: self.calls.append('settings'),
                          lambda: self.calls.append('quit'), self.calls.append)
        self.indicator = Indicator(actions, backend=self.panel, approved_urls={'third': {self.url}})
        self.addCleanup(self.indicator.close)

    def test_disabled_views_cannot_leak_and_actions_remain_available(self) -> None:
        self.indicator.update({'codex': Snapshot(StripValue('!', 'ignored'))}, self.config)
        self.assertNotIn('ignored', self.panel.description)
        self.assertNotIn('Codex', self.panel.items())
        for name in ('Refresh Now', 'Open Settings', 'Quit'):
            self.panel.items()[name].activate()
        self.assertEqual(self.calls, ['refresh', 'settings', 'quit'])
        with Image.open(self.panel.path) as image:
            self.assertIsNotNone(image.getbbox())

    def test_missing_and_order(self) -> None:
        self.config['providers']['openrouter']['enabled'] = True
        self.config['providers']['codex']['enabled'] = True
        self.config['appearance']['order'].reverse()
        self.indicator.update({}, self.config)
        self.assertLess(self.panel.description.index('--%'), self.panel.description.index('$--.--'))
        self.assertIn('weekly', self.panel.description)
        self.config['general']['show_disconnected'] = False
        self.indicator.update({'codex': Snapshot(StripValue('!', 'Unavailable'))}, self.config)
        self.assertNotIn('OpenRouter', self.panel.items())
        self.assertIn('Unavailable', self.panel.description)

    def test_generic_plain_menu_and_approved_link_only_on_click(self) -> None:
        third = {'enabled': True}
        config = dict(self.config, providers={'third': third})
        view = Snapshot(StripValue('12', 'Units'), (MenuLine('<b>Plain_text</b>'),),
                        (LinkAction('Dashboard', self.url), LinkAction('Other', self.url + '/other'),
                         LinkAction('Local', 'file:///example')))
        self.indicator.update({'third': view}, config)
        items = self.panel.items()
        self.assertFalse(items['<b>Plain_text</b>'].get_sensitive())
        self.assertNotIn('Other', items)
        self.assertNotIn('Local', items)
        self.assertEqual(self.calls, [])
        items['Dashboard'].activate()
        self.assertEqual(self.calls, [self.url])
        third['enabled'] = False
        self.indicator.update({}, config)
        items['Dashboard'].activate()
        self.assertEqual(self.calls, [self.url])

    def test_private_cache_rotation(self) -> None:
        names = set()
        for i in range(12):
            self.config['providers']['codex']['enabled'] = True
            self.indicator.update({'codex': Snapshot(StripValue(f'{i}%', 'Weekly remaining'))}, self.config)
            names.add(self.panel.path)
        self.assertEqual(len(names), 12)
        self.assertEqual(self.panel.path.parent, self.root / 'burnstrip')
        self.assertEqual(self.panel.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(sum(path.exists() for path in names), 8)
        self.indicator.close()
        self.assertTrue(self.panel.closed)
        self.assertFalse(any(path.exists() for path in names))

    def test_geometry_and_highlight(self) -> None:
        renderer = StripRenderer()
        style = self.config['appearance']
        values = {'openrouter': StripValue('$10.00', 'Balance', True), 'codex': StripValue('42%', 'Weekly')}
        image = renderer.render(values, style)
        self.assertEqual((image.mode, image.height), ('RGBA', 22))
        amber = bytes((246, 211, 45))
        self.assertIn(amber, image.convert('RGB').tobytes())
        style.update(show_icons=False, highlight_burn=False, provider_gap=4)
        text = renderer.render(values, style)
        self.assertEqual(image.width - text.width, 2 * (16 + 5) + 8)
        self.assertNotIn(amber, text.convert('RGB').tobytes())

    def test_callback_failure_stays_private(self) -> None:
        def reject() -> None:
            raise RuntimeError('private detail')

        actions = Actions(reject, reject, reject)
        indicator = Indicator(actions, backend=self.panel)
        self.addCleanup(indicator.close)
        indicator.update({}, self.config)
        item = self.panel.items()['Refresh Now']
        item.activate()
        self.assertIn('failed', item.get_label())
        self.assertNotIn('private detail', item.get_label())

    def test_fallback_font_and_missing_logo(self) -> None:
        renderer = StripRenderer(assets={'third': self.root / 'absent.png'}, fonts=())
        image = renderer.render({'third': StripValue('!', 'Offline')}, self.config['appearance'])
        self.assertIsNotNone(image.getbbox())
        self.assertEqual(image.height, 22)
