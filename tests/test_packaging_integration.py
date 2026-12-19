import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ai_usage_tracker import migration, startup
from ai_usage_tracker.config import ConfigError, default_config, save_config, validate_config
from ai_usage_tracker.paths import config_path, state_dir


class IntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.home = self.root / 'fake home'
        self.home.mkdir()
        self.stage = self.root / 'staged files'
        self.stage.mkdir()
        self.enterContext(patch.dict(os.environ, {
            'HOME': str(self.home), 'PATH': f'{self.root}:/usr/bin:/bin',
            'XDG_CONFIG_HOME': str(self.stage / 'config'), 'XDG_DATA_HOME': str(self.stage / 'data'),
            'XDG_STATE_HOME': str(self.stage / 'state'), 'XDG_CACHE_HOME': str(self.stage / 'cache'),
        }, clear=True))
        self.calls = self.home / 'calls'
        fake = self.root / 'systemctl'
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$HOME/calls"\n')
        fake.chmod(0o700)
        self.legacy = self.home / '.config/openrouter-lens/config.json'
        self.legacy.parent.mkdir(parents=True)

    def test_staged_lifecycle_and_explicit_login_changes(self) -> None:
        root = Path(__file__).resolve().parents[1]
        source = self.root / 'checkout %h with spaces'
        shutil.copytree(root / 'packaging', source / 'packaging')
        for name in ('install.sh', 'uninstall.sh', 'ai-usage-tracker'):
            shutil.copy2(root / name, source)
        package = source / 'ai_usage_tracker'
        package.mkdir()
        (package / '__init__.py').touch()
        (package / '__main__.py').write_text('print("synthetic startup")')
        unit = self.stage / 'config/systemd/user/ai-usage-tracker.service'
        desktop = self.stage / 'data/applications/ai-usage-tracker.desktop'
        install = [source / 'install.sh', '--stage', self.stage]
        subprocess.run(install, check=True)
        self.assertIn('Icon=utilities-system-monitor', desktop.read_text().splitlines())
        self.assertFalse(self.calls.exists())
        startup.set_login(True)
        icon = source / 'assets/ai-usage-tracker.png'
        icon.parent.mkdir()
        icon.write_bytes(b'fixture')
        subprocess.run(install, check=True)
        self.assertIn(f'Icon={icon}', desktop.read_text().splitlines())
        fields = dict(line.split('=', 1) for line in unit.read_text().splitlines() if '=' in line)
        self.assertEqual(fields['WantedBy'], 'graphical-session.target')
        result = subprocess.run(fields['ExecStart'].split(), cwd=fields['WorkingDirectory'].replace('%%', '%'),
                                text=True, capture_output=True, check=True)
        self.assertEqual(result.stdout.strip(), 'synthetic startup')
        startup.set_login(False)
        subprocess.run([source / 'uninstall.sh', '--stage', self.stage], check=True)
        self.assertFalse(unit.exists() or desktop.exists())
        self.assertEqual(self.calls.read_text().splitlines(), [
            '--user enable ai-usage-tracker.service', '--user disable ai-usage-tracker.service'])

    def test_non_boolean_cannot_change_login(self) -> None:
        with self.assertRaises(TypeError):
            startup.set_login(1)
        self.assertFalse(self.calls.exists())

    def test_login_errors_are_bounded_and_private(self) -> None:
        for error in (FileNotFoundError(), subprocess.TimeoutExpired('fixture', 5),
                      subprocess.CalledProcessError(1, 'fixture', stderr=b'private')):
            with patch('ai_usage_tracker.startup.subprocess.run', side_effect=error) as run:
                with self.assertRaises(RuntimeError) as caught:
                    startup.set_login(True)
                self.assertNotIn('private', str(caught.exception))
                self.assertLessEqual(run.call_args.kwargs['timeout'], 10)
                self.assertTrue(run.call_args.kwargs['check'])

    def test_draft_preserves_unrelated_settings_and_writes_nothing(self) -> None:
        current = default_config()
        current['appearance']['font_size'] = 15
        current['providers']['codex']['metric'] = 'session'
        save_config(current)
        original = config_path().read_bytes()
        self.legacy.write_text('{"openrouter_poll_seconds":45,"codex_warning_percent":18.5,'
                               '"launch_on_login":true,"enabled":true,"unknown":"ignored"}')
        draft = migration.migrate_settings()
        current['providers']['openrouter']['refresh_seconds'] = 45
        current['providers']['codex']['warning_percent'] = 18.5
        self.assertEqual(draft, validate_config(current))
        self.assertEqual(config_path().read_bytes(), original)
        self.assertFalse(state_dir().exists() or self.calls.exists())

    def test_invalid_or_missing_preferences_do_not_replace_defaults(self) -> None:
        for value in (None, '{}', '{', '{"codex_poll_seconds":0}'):
            if value is not None:
                self.legacy.write_text(value)
            with self.assertRaises(ConfigError):
                migration.migrate_settings()
            self.assertFalse(config_path().exists())

    def test_usage_import_requires_consent_and_preserves_existing_state(self) -> None:
        self.legacy.write_text('{"stale_after_failures":5}')
        state = self.home / '.local/state/openrouter-lens'
        state.mkdir(parents=True)
        (state / 'daily.json').write_text('{"baseline":"2.30","started":100}')
        periods = {key: {'at': 100, 'total': '1.00'} for key in ('today', 'week', 'month')}
        data = dict(periods, id='0123456789abcdef', last='1.50')
        source = state / 'key-periods.json'
        original = json.dumps(dict(data, unrelated='ignored'))
        source.write_text(original)
        draft = migration.migrate_settings()
        self.assertEqual(draft['advanced']['stale_after_failures'], 5)
        self.assertEqual(migration.migrate_usage(), ())
        self.assertFalse(state_dir().exists() or config_path().exists())
        self.assertCountEqual(migration.migrate_usage(opt_in=True), ['daily.json', 'key-periods.json'])
        self.assertEqual(json.loads((state_dir() / 'key-periods.json').read_text()), data)
        daily = state_dir() / 'daily.json'
        self.assertEqual(daily.stat().st_mode & 0o777, 0o600)
        daily.write_text('existing')
        self.assertEqual(migration.migrate_usage(opt_in=True), ())
        self.assertEqual(daily.read_text(), 'existing')
        self.assertEqual(source.read_text(), original)
        self.assertFalse(config_path().exists())
