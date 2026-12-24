import os
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

if os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') != '1':
    raise unittest.SkipTest('requires isolated Xvfb')

from PIL import Image

from ai_usage_tracker.config import default_config
from ai_usage_tracker.contracts import LinkAction, MenuLine, Snapshot, StripValue
from ai_usage_tracker.monitoring import Quota, Window
from ai_usage_tracker.providers.codex import CodexProvider, CodexSnapshot
from ai_usage_tracker.ui.indicator import Actions, Indicator
from ai_usage_tracker.ui.strip import StripRenderer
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
        self.indicator = Indicator(actions, backend=self.panel,
                                   approved_urls={'third': {self.url}, 'openrouter': {self.url}})
        self.addCleanup(self.indicator.close)

    def compact(self) -> None:
        self.indicator.actions = replace(self.indicator.actions, analytics=lambda: self.calls.append('analytics'))
        self.config['providers']['openrouter']['enabled'] = True
        self.config['providers']['codex']['enabled'] = True

    def labels(self) -> list[str]:
        return [item.get_label() for item in self.panel.menu.get_children() if item.get_label()]

    def test_compact_readings_and_actions(self) -> None:
        self.compact()
        router = Snapshot(StripValue('$42.75', 'OpenRouter balance'), (
            MenuLine('OpenRouter'), MenuLine('Balance: $42.75'), MenuLine('Key usage: $8'),
            MenuLine('Rate: $0.25/min · rolling $0.20/min'), MenuLine('Updated: Tue 12:00'),
            MenuLine('Today (UTC): $2.50 (since Tue 09:00)')), (LinkAction('Dashboard', self.url),))
        codex = Snapshot(StripValue('74%', 'Codex weekly allowance remaining: 74%'), (
            MenuLine('Session (5h): 38% remaining'), MenuLine('Resets: Tue 13:00'),
            MenuLine('Weekly (7d): 74% remaining'), MenuLine('Resets: Fri 10:00'),
            MenuLine('Codex credits: unlimited')))
        self.indicator.update({'codex': codex, 'openrouter': router}, self.config)
        self.assertEqual(self.labels(), [
            'OpenRouter balance: $42.75', 'Today (UTC): $2.50 (since Tue 09:00)', 'Burn rate: $0.25/min',
            'Codex', 'Session (5h): 38% remaining · Resets: Tue 13:00',
            'Weekly (7d): 74% remaining · Resets: Fri 10:00',
            'Open Analytics', 'Refresh Now', 'Open Settings', 'Quit'])
        self.assertEqual(self.calls, [])
        for label in self.labels()[-4:]:
            self.panel.items()[label].activate()
        self.assertEqual(self.calls, ['analytics', 'refresh', 'settings', 'quit'])
        with Image.open(self.panel.path) as image:
            self.assertEqual(image.height, 22)

    def test_compact_stale_and_unavailable(self) -> None:
        self.compact()
        failed = (MenuLine('Refresh failed'),)
        self.indicator.update({'openrouter': Snapshot(StripValue('$4', 'Balance', True), failed),
                               'codex': Snapshot(StripValue('!', 'Unavailable'), failed)}, self.config)
        self.assertEqual(self.labels()[:-4], ['OpenRouter balance: $4 · Stale — refresh failed',
                                             'Codex: Refresh failed'])

    def test_exported_insert_order_tracks_provider_changes(self) -> None:
        self.compact()
        self.config['providers']['claude']['enabled'] = True
        self.config['general']['show_disconnected'] = True
        self.indicator.update({}, self.config)
        menu = self.panel.menu
        # DBusMenu observes insert/remove, not Gtk.Menu.reorder_child().
        exported = menu.get_children()

        def insert(_, item: Gtk.MenuItem, position: int) -> None:
            exported.insert(position if position >= 0 else len(exported), item)

        menu.connect('insert', insert)
        menu.connect('remove', lambda _, item: exported.remove(item))
        router = Snapshot(StripValue('$4', 'Balance'), (MenuLine('Today: $2'), MenuLine('Rate: $1/min')))
        codex = CodexSnapshot(StripValue('0%', 'Weekly'), (
            MenuLine('Session (5h): 50% remaining'), MenuLine('Weekly (7d): 0% remaining')),
            quota=Quota(100, 'sample', (Window(18000, 50), Window(604800, 0))),
            resets=(), balance='13', banked_resets=2)
        views = {'claude': Snapshot(StripValue('60%', 'Weekly'), (MenuLine('Weekly: 60%'),)),
                 'codex': codex, 'openrouter': router}
        stale = Snapshot(router.strip, (MenuLine('Refresh failed'),))
        for reading, credits, enabled in [(router, True, True), (stale, False, True),
                                           (router, True, False), (router, True, True)]:
            self.config['providers']['codex']['show_credits'] = credits
            self.config['providers']['codex']['enabled'] = enabled
            self.indicator.update({**views, 'openrouter': reading}, self.config)
            self.assertEqual(exported, menu.get_children())
        self.assertEqual([item.get_label() or '|' for item in exported], [
            'OpenRouter balance: $4', 'Today: $2', 'Burn rate: $1/min', '|',
            'Codex', 'Session (5h): 50% remaining', 'Weekly (7d): 0% remaining · Exhausted',
            'Codex credits: 13 (not USD)', 'Banked reset credits: 2', '|', 'Claude', 'Weekly: 60%', '|',
            'Open Analytics', 'Refresh Now', 'Open Settings', 'Quit'])
        self.config['appearance']['order'] = ['claude', 'openrouter', 'codex']
        self.indicator.update(views, self.config)
        self.assertEqual(exported, menu.get_children())

    def test_open_menu_survives_polls_and_row_changes(self) -> None:
        self.compact()

        def poll(amount: str, extra: bool = False) -> None:
            lines = (MenuLine('Today: $2'),) if extra else ()
            self.indicator.update({'openrouter': Snapshot(StripValue(amount, 'Balance'), lines)}, self.config)

        poll('$4')
        menu = self.panel.menu
        menu.popup(None, None, None, None, 0, 0)
        self.addCleanup(menu.popdown)
        refresh = self.panel.items()['Refresh Now']
        menu.select_item(refresh)
        balance = self.panel.items()['OpenRouter balance: $4']
        changes = []
        balance.connect('notify::label', lambda item, _: changes.append(item.get_label()))
        for amount, extra in [('$4', False), ('$3', False), ('$3', True), ('$2', False)]:
            previous = self.panel.path
            poll(amount, extra)
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            self.assertIs(menu, self.panel.menu)
            self.assertTrue(menu.get_mapped())
            self.assertIs(menu.get_selected_item(), refresh)
            self.assertIs(self.panel.items()['OpenRouter balance: ' + amount], balance)
            self.assertEqual('Today: $2' in self.labels(), extra)
            if extra or amount == '$4':
                self.assertEqual(previous, self.panel.path)
        self.assertEqual(changes, ['OpenRouter balance: $3', 'OpenRouter balance: $2'])
        refresh.activate()
        self.assertEqual(self.calls, ['refresh'])

    def test_codex_balance_on_strip_and_menu(self) -> None:
        self.compact()
        prefs = self.config['providers']['codex']
        prefs['decimals'] = 2
        limits = {'primary': {'windowDurationMins': 10080, 'usedPercent': 26}}
        with patch('ai_usage_tracker.providers.codex.read_limits', return_value={'rateLimits': limits}):
            for credits, expected in [({'balance': '1234.8'}, '1,235'), ({'balance': '0.00'}, '0'),
                                      ({'unlimited': True, 'balance': '0'}, 'unlimited'),
                                      ({'balance': 'NaN'}, None), (None, None)]:
                limits['credits'] = credits
                sample = CodexProvider().poll(prefs)
                self.indicator.update({'codex': sample}, self.config)
                self.assertIn('74.00%', self.panel.description)
                if expected:
                    self.assertIn(expected + ' cr', self.panel.description)
                    self.assertTrue(any(s.startswith('Codex credits: ' + expected) for s in self.labels()))
                else:
                    self.assertNotIn(' cr', self.panel.description)
                    self.assertFalse(any('credits' in s for s in self.labels()))
                prefs['show_credits'] = False
                self.indicator.update({'codex': sample}, self.config)
                self.assertNotIn(' cr', self.panel.description)
                self.assertFalse(any('credits' in s for s in self.labels()))
                prefs['show_credits'] = True

    def test_compact_alert_and_reset_stay_with_their_windows(self) -> None:
        self.compact()
        quota = Quota(100, 'sample', (Window(18000, 5), Window(604800, 74)))
        codex = CodexSnapshot(StripValue('74%', 'Weekly remaining'), (
            MenuLine('Session (5h): 5% remaining'), MenuLine('Weekly (7d): 74% remaining'),
            MenuLine('Resets: Fri 10:00'), MenuLine('Banked reset credits: 99')),
            quota=quota, resets=((2, 200),), banked_resets=0)
        self.indicator.update({'codex': codex}, self.config)
        self.assertIn('Session (5h): 5% remaining · Critical', self.labels())
        self.assertIn('Weekly (7d): 74% remaining · Resets: Fri 10:00', self.labels())
        self.assertEqual([s for s in self.labels() if s.startswith('Banked')], ['Banked reset credits: 0'])
        self.config['providers']['codex']['show_credits'] = False
        self.indicator.update({'codex': codex}, self.config)
        self.assertFalse(any(s.startswith('Banked') for s in self.labels()))

    def test_compact_shared_warning_and_demo_allowance(self) -> None:
        self.compact()
        warning = MenuLine('Cannot save cooldowns; using memory until restart.')
        self.config['providers']['codex']['metric'] = 'session'
        self.indicator.update({
            'openrouter': Snapshot(StripValue('$8', 'Balance', True), (MenuLine('Rate: $2/min'), warning)),
            'codex': Snapshot(StripValue('38%', 'Codex session allowance remaining'), (warning,))}, self.config)
        self.assertEqual(self.labels().count(warning.text), 1)
        self.assertIn('High burn rate: $2/min', self.labels())
        self.assertIn('Session: 38% remaining', self.labels())

    def test_fallback_retains_details_and_dashboard_without_duplicate_heading(self) -> None:
        self.config['providers']['openrouter']['enabled'] = True
        router = Snapshot(StripValue('$8', 'Balance'), (MenuLine('OpenRouter'), MenuLine('Key usage: $2')),
                          (LinkAction('Dashboard', self.url),))
        self.indicator.update({'openrouter': router}, self.config)
        self.assertEqual(self.labels().count('OpenRouter'), 1)
        self.assertIn('Key usage: $2', self.labels())
        self.assertNotIn('Open Analytics', self.labels())
        self.panel.items()['Dashboard'].activate()
        self.assertEqual(self.calls, [self.url])

    def test_open_menu_keeps_selected_link_when_label_changes(self) -> None:
        self.config['providers']['openrouter']['enabled'] = True
        router = Snapshot(StripValue('$8', 'Balance'), links=(LinkAction('Dashboard', self.url),))
        self.indicator.update({'openrouter': router}, self.config)
        menu = self.panel.menu
        menu.popup(None, None, None, None, 0, 0)
        self.addCleanup(menu.popdown)
        link = self.panel.items()['Dashboard']
        menu.select_item(link)
        self.assertIs(menu.get_selected_item(), link)

        renamed = replace(router, links=(LinkAction('Usage', self.url),))
        self.indicator.update({'openrouter': renamed}, self.config)
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        self.assertTrue(menu.get_mapped())
        self.assertIs(menu.get_selected_item(), link)
        self.assertEqual(link.get_label(), 'Usage')
        link.activate()
        self.assertEqual(self.calls, [self.url])

    def test_changed_link_destination_replaces_callback(self) -> None:
        self.config['providers']['openrouter']['enabled'] = True
        other = 'https://example.invalid/usage'
        indicator = Indicator(self.indicator.actions, backend=self.panel,
                              approved_urls={'openrouter': {self.url, other}})
        self.addCleanup(indicator.close)
        router = Snapshot(StripValue('$8', 'Balance'), links=(LinkAction('Dashboard', self.url),))
        indicator.update({'openrouter': router}, self.config)
        old = self.panel.items()['Dashboard']
        changed = replace(router, links=(LinkAction('Dashboard', other),))
        indicator.update({'openrouter': changed}, self.config)
        old.activate()
        self.panel.items()['Dashboard'].activate()
        self.assertEqual(self.calls, [other])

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
        self.assertEqual(self.panel.path.parent, self.root / 'ai-usage-tracker')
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
