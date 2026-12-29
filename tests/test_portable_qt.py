import unittest
from unittest.mock import Mock, patch

from ai_usage_tracker import config, portable
from ai_usage_tracker.providers.openrouter import OpenRouterError
from ai_usage_tracker.qtapp import preferences


class Preferences(unittest.TestCase):
    def test_platform_defaults_and_stale_values(self):
        self.assertEqual(preferences.mode('win32', 'compact'), 'single')
        self.assertEqual(preferences.mode('darwin', None), 'full')
        self.assertEqual(preferences.mode('darwin', 'compact'), 'compact')
        self.assertEqual(preferences.mode('win32', 'providers'), 'providers')

    def test_draft_preserves_unedited_sections(self):
        current = config.default_config()
        current['updates']['automatic'] = False
        result = preferences.edit(current, {'providers.codex.warning_percent': '10.5'})
        self.assertEqual(result['providers']['codex']['warning_percent'], 10.5)
        self.assertEqual(result['updates'], current['updates'])
        self.assertEqual(current['providers']['codex']['warning_percent'], 20)

    def test_rejects_invalid_fields(self):
        for name, value in [('general.timezone', '../bad'), ('providers.codex.warning_percent', '5'),
                            ('appearance.font_size', 'x'), ('providers.openrouter.refresh_seconds', '90')]:
            with self.subTest(name=name), self.assertRaises(config.ConfigError):
                preferences.edit(config.default_config(), {name: value})

    def test_probe_never_stores_pending_key(self):
        load, save = Mock(), Mock()
        services = portable.Services(load_key=load, save_key=save)
        draft = config.default_config()
        router = draft['providers']['openrouter']
        router.update(enabled=True, credential_source='keyring')
        with patch('ai_usage_tracker.providers.openrouter._usage', side_effect=OSError('private')) as read:
            with self.assertRaises(OpenRouterError):
                preferences.probe(services, draft, 'openrouter', 'example')
            self.assertEqual(read.call_args.args[0], 'example')
        load.assert_not_called()
        save.assert_not_called()
