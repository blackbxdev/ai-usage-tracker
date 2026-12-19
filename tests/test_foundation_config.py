import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage_tracker.config import ConfigError, default_config, load_config, save_config
from ai_usage_tracker.migration import migrate_legacy
from ai_usage_tracker.paths import cache_dir, config_path, state_dir


class FoundationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {
            'HOME': str(self.home), 'XDG_CONFIG_HOME': str(self.home / 'prefs'),
            'XDG_STATE_HOME': str(self.home / 'state'), 'XDG_CACHE_HOME': str(self.home / 'cache'),
        }))
        self.old = self.home / '.config/openrouter-lens/config.json'
        self.old.parent.mkdir(parents=True)
        self.state = self.home / '.local/state/openrouter-lens'
        self.state.mkdir(parents=True)

    def test_dynamic_paths(self) -> None:
        self.assertEqual(config_path(), self.home / 'prefs/ai-usage-tracker/config.json')
        self.assertEqual(state_dir(), self.home / 'state/ai-usage-tracker')
        self.assertEqual(cache_dir(), self.home / 'cache/ai-usage-tracker')
        os.environ.update(XDG_CONFIG_HOME='', XDG_STATE_HOME='relative', XDG_CACHE_HOME='')
        self.assertEqual(config_path(), self.home / '.config/ai-usage-tracker/config.json')
        self.assertEqual(state_dir(), self.home / '.local/state/ai-usage-tracker')
        self.assertEqual(cache_dir(), self.home / '.cache/ai-usage-tracker')

    def test_first_load_is_passive(self) -> None:
        self.old.write_text('{"codex_poll_seconds":45}')
        self.assertEqual(migrate_legacy(), ())
        data = load_config()
        self.assertFalse(config_path().exists())
        self.assertFalse(data['providers']['openrouter']['enabled'])
        self.assertFalse(data['providers']['codex']['enabled'])
        data['appearance']['order'].clear()
        self.assertEqual(default_config()['appearance']['order'], ['openrouter', 'codex', 'claude'])

    def test_private_round_trip(self) -> None:
        data = default_config()
        data['general'].update(timezone='America/Edmonton', time_format='24h')
        data['providers']['openrouter'].update(workspace_id='ws_test', credential_source='keyring')
        data['providers']['codex'].update(enabled=True, warning_percent=25.5)
        save_config(data)
        self.assertEqual(load_config(), data)
        self.assertEqual(config_path().stat().st_mode & 0o777, 0o600)
        self.assertEqual(config_path().parent.stat().st_mode & 0o777, 0o700)

    def test_invalid_documents_remain_intact(self) -> None:
        config_path().parent.mkdir(parents=True)
        for raw in (b'[]', b'{}', b'\xff', b'{', b'{"version":true}', b'{"version":2}',
                    b'{"version":2,"version":1}', b'{"version":1,"providers":null}'):
            config_path().write_bytes(raw)
            with self.subTest(raw=raw), self.assertRaises(ConfigError):
                load_config()
            self.assertEqual(config_path().read_bytes(), raw)

    def test_invalid_edits_never_replace_saved_data(self) -> None:
        save_config(default_config())
        for path, value in (
            ('general.timezone', '../test'), ('general.time_format', '12'),
            ('notifications.enabled', 1), ('appearance.icon_gap', -1),
            ('appearance.order', ['codex', 'codex']), ('advanced.stale_after_failures', False),
            ('providers.codex.critical_percent', 20), ('providers.codex.warning_percent', float('nan')),
            ('providers.codex.credential_source', 'other'), ('providers.codex.decimals', -1),
            ('providers.openrouter.refresh_seconds', 90), ('providers.codex.cooldown_seconds', 2147484),
            ('providers.openrouter.burn_alert_per_minute', 'Infinity'),
            ('providers.openrouter.burn_alert_per_minute', 1), ('providers.openrouter.api_key', 'ignored'),
        ):
            data = json.loads(json.dumps(default_config()))
            node = data
            *parents, key = path.split('.')
            for parent in parents:
                node = node[parent]
            node[key] = value
            with self.subTest(path=path), self.assertRaises(ConfigError):
                save_config(data)
        self.assertEqual(load_config(), default_config())

    def test_failed_replace_leaves_only_previous_config(self) -> None:
        save_config(default_config())
        with patch('os.replace', side_effect=OSError), self.assertRaises(OSError):
            save_config({'version': 1, 'general': {'time_format': '12h'}})
        self.assertEqual(list(config_path().parent.iterdir()), [config_path()])
        self.assertEqual(load_config(), default_config())

    def test_import_preferences_once_without_opt_ins(self) -> None:
        original = '{"openrouter_poll_seconds":40,"burn_alert_dollars_per_minute":"2.50",' \
                   '"codex_warning_percent":25,"stale_after_failures":6,"extra":"discard"}'
        self.old.write_text(original)
        self.assertEqual(migrate_legacy(opt_in=True), ('config.json',))
        self.assertEqual(self.old.read_text(), original)
        expected = default_config()
        expected['providers']['openrouter'].update(refresh_seconds=40, burn_alert_per_minute='2.50')
        expected['providers']['codex']['warning_percent'] = 25
        expected['advanced']['stale_after_failures'] = 6
        self.assertEqual(load_config(), expected)
        self.old.write_text('{"codex_poll_seconds":45}')
        self.assertEqual(migrate_legacy(opt_in=True), ())
        self.assertEqual(load_config(), expected)

    def test_state_allowlist(self) -> None:
        alert = {'level': 1, 'last_sent': 100.5}
        period = {'at': 100, 'total': '1.2'}
        files = {
            'daily.json': {'started': 100, 'baseline': '1.20'},
            'alerts.json': {'openrouter-burn': alert, 'codex:0123456789abcdef:window:18000': alert},
            'key-periods.json': {'id': '0123456789abcdef', 'last': '2',
                                 'today': period, 'week': period, 'month': period},
        }
        for name, data in files.items():
            (self.state / name).write_text(json.dumps(dict(data, extra='discard')))
        self.assertCountEqual(migrate_legacy(opt_in=True), files)
        for name, data in files.items():
            target = state_dir() / name
            self.assertEqual(json.loads(target.read_text()), data)
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            self.assertIn('discard', (self.state / name).read_text())

    def test_skip_malformed_and_linked_files(self) -> None:
        self.old.write_text('{"openrouter_poll_seconds":true}')
        (self.state / 'alerts.json').write_text('{')
        (self.state / 'key-periods.json').write_text('{"id":"discard"}')
        other = self.home / 'other'
        other.write_text('{"baseline":"2","started":1}')
        (self.state / 'daily.json').symlink_to(other)
        self.assertEqual(migrate_legacy(opt_in=True), ())
        self.assertFalse(config_path().exists())
        self.assertFalse(state_dir().exists())

    def test_existing_state_is_never_replaced(self) -> None:
        (self.state / 'daily.json').write_text('{"baseline":"2","started":1}')
        state_dir().mkdir(parents=True)
        target = state_dir() / 'daily.json'
        target.write_text('existing')
        self.assertEqual(migrate_legacy(opt_in=True), ())
        self.assertEqual(target.read_text(), 'existing')

    def test_import_loses_race_to_first_save(self) -> None:
        self.old.write_text('{"codex_poll_seconds":45}')
        link = os.link

        def competing_save(source: str, target: Path) -> None:
            target.write_text('first writer')
            link(source, target)

        with patch('os.link', side_effect=competing_save):
            self.assertEqual(migrate_legacy(opt_in=True), ())
        self.assertEqual(config_path().read_text(), 'first writer')
        self.assertEqual(list(config_path().parent.iterdir()), [config_path()])

    def test_partial_v1_fills_defaults_without_rewriting(self) -> None:
        config_path().parent.mkdir(parents=True)
        source = '{"version":1,"general":{"time_format":"12h"}}'
        config_path().write_text(source)
        expected = default_config()
        expected['general']['time_format'] = '12h'
        self.assertEqual(load_config(), expected)
        self.assertEqual(config_path().read_text(), source)
