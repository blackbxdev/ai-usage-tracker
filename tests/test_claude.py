import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_usage_tracker.config import save_config, validate_config, write_document
from ai_usage_tracker.paths import state_dir
from ai_usage_tracker.analytics.claude import ClaudeHistory, display
from ai_usage_tracker.providers.claude import Observation, Window, ClaudeProvider


class ClaudeTests(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home, XDG_STATE_HOME=home, XDG_CONFIG_HOME=home,
                                     CLAUDE_CONFIG_DIR=''))
        self.config = validate_config({'version': 1, 'appearance': {'order': ['codex', 'openrouter']}})
        self.path = state_dir() / 'claude.json'
        self.reset = int(time.time()) + 3600
        self.payload = json.dumps({'workspace': 'PRIVATE', 'session_id': 'PRIVATE', 'rate_limits': {
            'five_hour': {'used_percentage': True, 'resets_at': self.reset},
            'seven_day': {'used_percentage': 92.5, 'resets_at': self.reset}, 'spend_limit': 'PRIVATE'}})

    def invoke(self, text):
        return subprocess.run([sys.executable, '-S', '-m', 'ai_usage_tracker', '--claude-statusline'],
                              input=text, capture_output=True, text=True, timeout=5)

    def test_upgrade_off(self):
        self.assertFalse(self.config['providers']['claude']['enabled'])
        self.assertEqual(self.invoke(self.payload).returncode, 0)
        self.assertFalse(self.path.exists())

    def test_private_partial_without_desktop(self):
        self.config['providers']['claude']['enabled'] = True
        save_config(self.config)
        result = self.invoke(self.payload)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertNotIn('PRIVATE', result.stdout + self.path.read_text())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(set(json.loads(self.path.read_text())), {'observed_at', 'seven_day'})

    def test_invalid_never_replaces(self):
        self.config['providers']['claude']['enabled'] = True
        save_config(self.config)
        self.invoke(self.payload)
        original = self.path.read_bytes()
        for bad in ('PRIVATE', ' '*65537+self.payload, '{}', self.payload.replace('92.5', 'NaN'),
                    self.payload.replace('92.5', '101'), self.payload.replace('92.5', '-1')):
            self.assertNotIn('PRIVATE', self.invoke(bad).stderr)
            self.assertEqual(self.path.read_bytes(), original)

    def test_repeated_cli_output_preserves_stale_observation_and_history(self):
        self.config['providers']['claude'].update(enabled=True, alerts_enabled=True)
        save_config(self.config)
        first = self.invoke(self.payload)
        self.assertIn('7.5%', first.stdout)
        original = json.loads(self.path.read_bytes())
        original['observed_at'] -= 901
        write_document(self.path, original, replace=True)
        history = ClaudeHistory(state_dir() / 'claude-history.json')
        provider = ClaudeProvider()
        sample = provider.poll({}).observation
        self.assertEqual(len(history.accept(sample, self.config, original['observed_at'])), 1)
        replay = self.payload.replace('PRIVATE', 'OTHER').replace('92.5', '92.50')
        repeated = self.invoke(replay)
        self.assertEqual((repeated.returncode, repeated.stdout, repeated.stderr), (0, first.stdout, ''))
        current = provider.poll({}).observation
        self.assertEqual(current, sample)
        self.assertIn('Stale', display(current, self.config, time.time()).menu[0].text)
        self.assertFalse(history.accept(current, self.config, time.time()))
        self.assertEqual(history.rows, [sample])
        changed = self.payload.replace('92.5', '93')
        for text in (changed, changed.replace(str(self.reset), str(self.reset + 600))):
            self.assertEqual(self.invoke(text).returncode, 0)
            current = provider.poll({}).observation
            history.accept(current, self.config, time.time())
            self.assertTrue(current and current.fresh(time.time()))
        self.assertEqual(len(history.rows), 3)
        self.assertNotIn('PRIVATE', self.path.read_text())

    def test_weekly_suppression_survives_eviction_and_restart(self):
        self.config['providers']['claude'].update(enabled=True, alerts_enabled=True)
        path = state_dir() / 'claude-history.json'
        weekly = Observation(1000, (None, Window(95, 6000)))
        session = [Observation(t, (Window(t % 50, 5000), None)) for t in range(1001, 3001)]
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                path.unlink(missing_ok=True)
                history = ClaudeHistory(path)
                if legacy:
                    write_document(path, {'observations': [weekly.document()]}, replace=True)
                    history.load(1000)
                else:
                    self.assertEqual(len(history.accept(weekly, self.config, 1000)), 1)
                history.rows.extend(session[:-1])
                self.assertFalse(history.accept(session[-1], self.config, 3000))
                self.assertEqual(history.rows, session)
                restarted = ClaudeHistory(path)
                again = Observation(3001, (None, Window(96, 6000)))
                self.assertFalse(restarted.accept(again, self.config, 3001))
                renewed = Observation(6001, (None, Window(96, 9000)))
                self.assertEqual(len(restarted.accept(renewed, self.config, 6001)), 1)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_expiry_and_stale(self):
        sample = Observation(1000, (Window(100, 1010), Window(0, 3000)))
        self.assertEqual(display(sample, self.config, 1001).strip.text, '0%')
        expired = display(sample, self.config, 1010)
        self.assertEqual(expired.strip.text, '--%')
        self.assertIn('100% remaining', expired.menu[2].text)
        self.config['providers']['claude']['metric'] = 'weekly'
        self.assertEqual(display(sample, self.config, 1010).strip.text, '100%')
        stale = display(sample, self.config, 1900)
        self.assertIn('Stale', stale.menu[0].text)
        self.assertEqual(stale.strip.text, '--%')

    def test_history_and_alerts_survive_repeated_reads_and_restart(self):
        self.config['providers']['claude'].update(enabled=True, alerts_enabled=True)
        sample = Observation(1000, (Window(95, 2000), None))
        path = state_dir() / 'claude-history.json'
        history = ClaudeHistory(path)
        self.assertEqual(len(history.accept(sample, self.config, 1001)), 1)
        for reader in (history, ClaudeHistory(path)):
            self.assertFalse(reader.accept(sample, self.config, 1100))
            self.assertEqual(reader.rows, [sample])
        self.assertFalse(history.accept(Observation(1200, sample.windows), self.config, 1200))
        self.assertFalse(history.accept(Observation(1300, (None, Window(98, 5000))), self.config, 2300))
        self.assertEqual(len(history.rows), 2)

    @unittest.skipUnless(os.getenv('AI_USAGE_TRACKER_TEST_XVFB') == '1', 'isolated Xvfb only')
    def test_gtk_bridge_and_managed_package(self):
        from ai_usage_tracker.claude_setup import command, configure
        from ai_usage_tracker.ui.analytics import AnalyticsWindow
        from ai_usage_tracker.analytics import Analytics
        from ai_usage_tracker.ui.compact_menu import compact_rows
        from ai_usage_tracker.updates.release import archive, _stage
        self.config['providers']['claude'].update(enabled=True, metric='weekly', decimals=1)
        save_config(self.config)
        root = Path.home() / "managed user's install"
        release = root / 'releases/v2.1.0'
        release.mkdir(parents=True)
        files = {str(p): p.read_bytes() for p in Path('ai_usage_tracker').rglob('*.py')}
        files.update({str(p): p.read_bytes() for p in Path('assets/providers').glob('*.png')})
        for name in ('assets/ai-usage-tracker.png', 'LICENSE', 'docs/UPDATES.md'):
            files[name] = Path(name).read_bytes()
        _stage(bytearray(archive(files)), release)
        (root / 'current').symlink_to(release)
        with patch('ai_usage_tracker.claude_setup.ROOT', root):
            cmd = command(release)
        newer = release.with_name('v2.1.1')
        release.rename(newer)
        (root / 'current').unlink()
        (root / 'current').symlink_to(newer)
        self.assertIn('/current', cmd)
        self.assertNotIn('v2.1.0', cmd)
        result = subprocess.run(['bash', '-c', cmd], cwd=Path.home(), input=self.payload,
                                text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        history = Analytics()
        window = AnalyticsWindow(history, self.config, lambda _: None)
        self.addCleanup(window.destroy)
        self.assertIn('Waiting', window.claude_status.get_text())
        obs = ClaudeProvider().poll({}).observation
        history.claude.accept(obs, self.config, time.time())
        window.refresh(self.config)
        self.assertIn('7.5%', window.claude_history.get_text())
        self.assertIn('Resets:', window.claude_status.get_text())
        self.assertFalse(history.codex)
        view = display(obs, self.config, time.time())
        self.assertIn('7.5%', compact_rows('claude', view, self.config)[3])
        settings = Path.home() / '.claude/settings.json'
        write_document(settings, {'statusLine': {'type': 'command', 'command': 'cat'}}, replace=False)
        configure(True, lambda _: None)
        wrapper = json.loads(settings.read_text())['statusLine']['command']
        self.path.unlink()
        result = subprocess.run(['bash', '-c', wrapper], input=self.payload,
                                text=True, capture_output=True, timeout=5)
        self.assertEqual(result.stdout, self.payload)
        self.assertEqual(result.stderr, '')
        self.assertNotIn('PRIVATE', self.path.read_text())
