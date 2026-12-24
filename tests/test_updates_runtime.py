import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ai_usage_tracker import config
from ai_usage_tracker.updates import controller


class Preferences(unittest.TestCase):
    def test_legacy_defaults(self) -> None:
        self.assertEqual(config.validate_config({'version': 1}).get('updates'),
                         {'automatic': True, 'notify': True, 'interval_hours': 24, 'channel': 'stable', 'beta_hours': 1})

    def test_strict_preferences(self) -> None:
        for hours in (12, 24, 48):
            data = config.validate_config({'version': 1, 'updates': {'interval_hours': hours}})
            self.assertEqual(data['updates']['interval_hours'], hours)
        invalid_cases: list[config.Document] = [{'automatic': 1}, {'notify': 'yes'}, {'interval_hours': 24.0},
                                                {'interval_hours': 36}, {'channel': 'dev'}, {'beta_hours': True}]
        for invalid in invalid_cases:
            with self.assertRaises(config.ConfigError):
                config.validate_config({'version': 1, 'updates': invalid})


def parse(tag: str) -> tuple[int, int, int]:
    if not re.fullmatch(r'v\d+\.\d+\.\d+', tag):
        raise ValueError(tag)
    major, minor, patch_number = tag[1:].split('.')
    return int(major), int(minor), int(patch_number)


class Failure(Exception):
    def __init__(self, retry_after: int = 0) -> None:
        self.retry_after = retry_after


class Updates(unittest.TestCase):
    def setUp(self) -> None:
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_STATE_HOME=root, XDG_CONFIG_HOME=root + '/config'))
        self.path = Path(root, 'ai-usage-tracker/updates.json')
        self.now = 1700000000
        self.cfg = config.default_config()
        self.fetch = Mock(return_value=SimpleNamespace(tag='v1.10.0', notes='<b>plain</b>', url='file:///bad'))
        self.notify, self.launch = Mock(), Mock()
        self.enterContext(patch.dict(sys.modules, {
            'ai_usage_tracker.version': SimpleNamespace(VERSION='1.1.0'),
            'ai_usage_tracker.updates.versions': SimpleNamespace(parse=parse),
            'ai_usage_tracker.updates.checker': SimpleNamespace(fetch_latest=self.fetch, UpdateError=Failure),
        }))
        self.jobs = []
        self.callbacks = []
        self.enterContext(patch.object(controller, 'ThreadPoolExecutor')).return_value.submit.side_effect = self.jobs.append
        self.enterContext(patch.object(controller, 'GLib', SimpleNamespace(idle_add=self.callbacks.append)))
        self.restart()

    def restart(self) -> None:
        if hasattr(self, 'updates'):
            self.updates.close()
        self.updates = controller.Controller(self.notify, self.launch, clock=lambda: self.now, monotonic=lambda: self.now)
        self.addCleanup(self.updates.close)
        self.updates.configure(self.cfg)

    def finish(self) -> None:
        self.jobs.pop(0)()
        self.callbacks.pop(0)()
        while self.jobs:
            self.jobs.pop(0)()

    def test_start_delay_overlap_and_interval(self) -> None:
        self.now += 59
        self.updates.tick()
        self.assertFalse(self.jobs)
        self.now += 1
        self.updates.tick()
        self.updates.check_now()
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual(self.updates.snapshot()['status'], 'busy')
        self.finish()
        self.restart()
        self.now += 86399
        self.updates.tick()
        self.assertFalse(self.jobs)
        self.now += 1
        self.updates.tick()
        self.assertEqual(len(self.jobs), 1)

    def test_beta_outage_keeps_stable_offer(self) -> None:
        self.cfg['updates']['channel'] = 'beta'
        self.updates.configure(self.cfg)
        candidate = SimpleNamespace(tag='v2.4.0-beta.1', commit='a' * 40, notes='Preview')
        with patch('ai_usage_tracker.updates.beta.latest', side_effect=[candidate, OSError(), ValueError(), candidate]):
            self.updates.check_now()
            self.finish()
            self.notify.reset_mock()
            self.fetch.return_value.tag = 'v2.3.0'
            for _ in range(2):
                self.updates.check_now()
                self.finish()
                state = self.updates.snapshot()
                self.assertEqual((state['status'], state['latest'], state['commit']), ('available', 'v2.3.0', ''))
                self.assertTrue(state['beta_unavailable'] and state['available'] and state['can_check'])
                self.assertTrue(state['url'].endswith('/releases/tag/v2.3.0'))
                self.restart()
                self.assertTrue(self.updates.snapshot()['beta_unavailable'])
            self.notify.assert_called_once()
            self.updates.check_now()
            self.finish()
            self.assertFalse(self.updates.snapshot()['beta_unavailable'])

    def test_beta_cache_timing_and_final(self) -> None:
        candidate = SimpleNamespace(tag='v1.11.0-beta.10', commit='a' * 40, notes='Test')
        latest = self.enterContext(patch('ai_usage_tracker.updates.beta.latest', return_value=candidate))
        self.updates.check_now()
        self.finish()
        latest.assert_not_called()
        self.cfg['updates']['channel'] = 'beta'
        self.updates.configure(self.cfg)
        self.assertFalse(self.updates.snapshot()['latest'])
        self.updates.check_now()
        self.finish()
        self.assertEqual(self.notify.call_count, 2)
        self.restart()
        self.assertEqual(self.updates.snapshot()['commit'], candidate.commit)
        self.now += 3599
        self.updates.tick()
        self.assertFalse(self.jobs)
        self.now += 1
        candidate.tag = 'v1.11.0-beta.9'
        self.updates.tick()
        self.finish()
        self.assertEqual(self.updates.snapshot()['latest'], 'v1.11.0-beta.10')
        self.fetch.return_value.tag = 'v1.11.0'
        self.updates.check_now()
        self.finish()
        self.assertEqual(self.updates.snapshot()['latest'], 'v1.11.0')
        self.assertEqual(self.updates.snapshot()['channel'], 'beta')
        self.updates.check_now()
        self.cfg['updates']['channel'] = 'stable'
        self.updates.configure(self.cfg)
        self.finish()
        self.assertEqual(self.updates.snapshot()['latest'], 'v1.10.0')

    def test_manual_when_disabled_and_fixed_url(self) -> None:
        self.cfg['updates']['automatic'] = False
        self.updates.configure(self.cfg)
        self.now += 100
        self.updates.tick()
        self.assertFalse(self.jobs)
        self.updates.check_now()
        self.finish()
        self.restart()
        self.updates.view_release()
        self.launch.assert_called_once_with('https://github.com/blackbxdev/ai-usage-tracker/releases/tag/v1.10.0')
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('file:', self.path.read_text())

    def test_failure_retry_and_rate_limit_survive_restart(self) -> None:
        for delay in (0, 7200):
            self.fetch.side_effect = Failure(delay)
            self.updates.check_now()
            self.finish()
            self.restart()
            self.assertEqual(self.updates.snapshot()['status'], 'offline')
            self.assertEqual(self.updates.snapshot()['retry_at'], self.now + max(3600, delay))
            self.assertIs(self.updates.snapshot()['can_check'], False)
            self.now += max(3600, delay) - 1
            self.updates.tick()
            self.updates.check_now()
            self.assertFalse(self.jobs)
            self.now += 1

    def test_cooldown_expiry_notifies_once_without_automatic_checks(self) -> None:
        self.cfg['updates']['automatic'] = False
        self.fetch.side_effect = Failure(7200)
        self.updates.check_now()
        self.finish()
        self.restart()
        seen = []
        self.updates.subscribe(lambda: seen.append(self.updates.snapshot()))
        self.now += 7199
        self.updates.tick()
        self.assertFalse(seen)
        self.now += 1
        self.updates.tick()
        self.updates.tick()
        self.assertEqual(len(seen), 1)
        self.assertIs(seen[0]['can_check'], True)
        self.assertIsNone(seen[0]['retry_at'])
        self.assertFalse(self.jobs)

    def test_manual_check_eligibility(self) -> None:
        self.assertIs(self.updates.snapshot()['can_check'], True)
        self.updates.check_now()
        self.assertIs(self.updates.snapshot()['can_check'], False)
        self.assertIsNone(self.updates.snapshot()['retry_at'])
        self.finish()
        self.assertIs(self.updates.snapshot()['can_check'], True)
        self.updates.close()
        self.assertIs(self.updates.snapshot()['can_check'], False)

    def test_remind_once_across_restarts(self) -> None:
        self.updates.check_now()
        self.finish()
        self.assertTrue(self.updates.snapshot()['can_remind'])
        self.updates.remind_later()
        self.assertFalse(self.updates.snapshot()['can_remind'])
        self.assertEqual(self.updates.snapshot()['status'], 'deferred')
        self.now += 86399
        self.restart()
        self.updates.tick()
        self.assertFalse(self.updates.snapshot()['available'])
        self.assertEqual(self.updates.snapshot()['status'], 'deferred')
        self.now += 1
        self.updates.tick()
        self.assertEqual(self.updates.snapshot()['status'], 'available')
        self.jobs.pop()()
        self.assertFalse(self.updates.snapshot()['can_remind'])
        self.restart()
        self.updates.tick()
        self.assertFalse(self.updates.snapshot()['can_remind'])
        self.updates.remind_later()
        self.assertTrue(self.updates.snapshot()['available'])
        self.assertEqual(self.notify.call_count, 2)
        self.assertFalse(self.jobs)
        self.fetch.return_value.tag = 'v1.11.0'
        self.updates.check_now()
        self.finish()
        self.assertTrue(self.updates.snapshot()['can_remind'])

    def test_mute_skip_and_new_version(self) -> None:
        self.cfg['notifications']['enabled'] = False
        self.updates.configure(self.cfg)
        self.updates.check_now()
        self.finish()
        self.updates.skip()
        self.assertEqual(self.updates.snapshot()['status'], 'skipped')
        self.cfg['notifications']['enabled'] = True
        self.restart()
        self.updates.check_now()
        self.finish()
        self.assertFalse(self.updates.snapshot()['available'])
        self.assertEqual(self.updates.snapshot()['status'], 'skipped')
        self.notify.assert_not_called()
        self.fetch.return_value.tag = 'v2.0.0'
        self.updates.check_now()
        self.finish()
        self.notify.assert_called_once()

    def test_corrupt_cache_and_older_release(self) -> None:
        self.path.parent.mkdir()
        self.path.write_text('{"tag":"../../bad","last_checked":true}')
        self.restart()
        self.updates.view_release()
        self.launch.assert_not_called()
        self.fetch.return_value.tag = 'v1.0.9'
        self.updates.check_now()
        self.finish()
        self.assertEqual(self.updates.snapshot()['status'], 'current')
        self.notify.assert_not_called()

    def test_shutdown_discards_pending_completion(self) -> None:
        changed = Mock()
        unsubscribe = self.updates.subscribe(changed)
        self.updates.check_now()
        unsubscribe()
        self.jobs.pop()()
        self.assertFalse(self.path.exists())
        self.updates.close()
        self.callbacks.pop()()
        changed.assert_called_once()
        self.assertFalse(self.path.exists())
        self.assertFalse(self.jobs)

    def test_disabled_auto_discards_inflight_release(self) -> None:
        self.now += 60
        self.updates.tick()
        self.cfg['updates']['automatic'] = False
        self.updates.configure(self.cfg)
        self.finish()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.updates.snapshot()['status'], 'idle')

    def test_rollback_rebases_interval_without_duplicate_notification(self) -> None:
        self.updates.check_now()
        self.finish()
        self.now -= 1000000
        self.restart()
        self.assertEqual(self.updates.snapshot()['last_checked'], self.now)
        self.now += 86400
        self.updates.tick()
        self.finish()
        self.notify.assert_called_once()

    def test_cache_survives_failure_and_older_response(self) -> None:
        self.fetch.side_effect = [self.fetch.return_value, Failure(), SimpleNamespace(tag='v1.2.0', notes='old')]
        self.updates.check_now()
        self.finish()
        self.updates.check_now()
        self.finish()
        self.restart()
        self.assertEqual(self.updates.snapshot()['notes'], '<b>plain</b>')
        self.now += 3600
        self.updates.tick()
        self.finish()
        self.assertEqual(self.updates.snapshot()['latest'], 'v1.10.0')
        self.notify.assert_called_once()
