import os
from dataclasses import replace
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from ai_usage_tracker import config, paths
from ai_usage_tracker.monitoring import Window
from ai_usage_tracker.providers.codex import CodexProvider
from ai_usage_tracker.providers.openrouter import OpenRouterProvider
from ai_usage_tracker.registry import Registry
from ai_usage_tracker.scheduler import Complete, Scheduler, Work
from ai_usage_tracker.readings import Readings


class Isolated(TestCase):
    def setUp(self) -> None:
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=root, XDG_CONFIG_HOME=root + '/config',
                                     XDG_CACHE_HOME=root + '/cache', XDG_STATE_HOME=root + '/state'))
        self.data = config.default_config()
        self.data['general'].update(timezone='America/Edmonton', time_format='24h')
        self.router = self.data['providers']['openrouter']
        self.codex = self.data['providers']['codex']
        self.router['enabled'] = self.codex['enabled'] = True
        self.sent = []


class AcceptedTests(Isolated):
    def test_codex_account_switch_keeps_alerts_and_recoveries_separate(self) -> None:
        readings = Readings(self.sent.append)
        counts = []
        for account, used in [('fixture-A', 99), ('fixture-B', 99), ('fixture-C', 10)]:
            result = {'accountId': account, 'rateLimits': {
                'primary': {'windowDurationMins': 10080, 'usedPercent': used}}}
            with patch('ai_usage_tracker.providers.codex.read_limits', return_value=result):
                sample = CodexProvider().poll(self.codex)
            readings.accept(sample, self.data)
            counts.append(len(self.sent))
            self.assertNotIn(account, sample.quota.scope + repr(sample) + repr(self.sent))
        self.assertEqual(counts, [1, 2, 2])
        self.assertTrue(all(alert.critical and not alert.recovery for alert in self.sent))
        self.assertNotIn('fixture-', (paths.state_dir() / 'alerts.json').read_text())

    def test_codex_fallback_is_stable_and_separate_from_known_account(self) -> None:
        limits = {'primary': {'windowDurationMins': 10080, 'usedPercent': 99}}
        for identity in ({}, {'accountId': None}, {'accountId': ' '}, {'accountId': 7},
                         {'accountId': '0123456789abcdef'}, {'accountId': '0123456789abcdef'}):
            with patch('ai_usage_tracker.providers.codex.read_limits', return_value={'rateLimits': limits, **identity}):
                sample = CodexProvider().poll(self.codex)
            self.assertNotEqual(sample.quota.scope, '0123456789abcdef')
            Readings(self.sent.append).accept(sample, self.data)
        self.assertEqual(len(self.sent), 2)
        self.assertNotIn('0123456789abcdef', (paths.state_dir() / 'alerts.json').read_text())

    def test_typed_quota_and_local_reset(self) -> None:
        limits = {'primary': {'windowDurationMins': 10080, 'usedPercent': 97, 'resetsAt': 1704067200},
                  'secondary': {'windowDurationMins': 300, 'usedPercent': 12}}
        with patch('ai_usage_tracker.providers.codex.read_limits', return_value={'rateLimits': limits}):
            sample = CodexProvider().poll(self.codex)
        self.assertEqual(sample.quota.windows, (Window(604800, 3), Window(18000, 88)))
        result = Readings(self.sent.append).accept(sample, self.data)
        self.assertTrue(any('17:00' in line.text for line in result.menu))
        self.assertTrue(self.sent[0].critical)

    def test_only_current_completions_touch_state(self) -> None:
        queue = []
        registry = Registry()
        registry.register(OpenRouterProvider(lambda _: 'fixture', clock=lambda: 1704067200))
        callback = Mock(side_effect=lambda value: value)
        scheduler = Scheduler(registry, lambda work, done: queue.append((work, done)), accept=callback)
        scheduler.configure(self.data)
        scheduler.tick()
        work, late = queue.pop()
        with patch('ai_usage_tracker.providers.openrouter._read', side_effect=[
                {'total_usage': '1', 'total_credits': '10'}, {'usage': '1'}]):
            sample = work()
        self.assertIsNotNone(sample)
        self.router['decimals'] = 3
        scheduler.configure(self.data)
        late(sample)
        callback.assert_not_called()
        scheduler.tick()
        _, complete = queue.pop()
        complete(sample)
        complete(sample)
        callback.assert_called_once_with(sample)

    def test_burn_rollover_and_restart(self) -> None:
        readings = Readings(self.sent.append)
        with patch('ai_usage_tracker.providers.openrouter._read', side_effect=[
                {'total_usage': '10', 'total_credits': '100'}, {'usage': '3'}]):
            sample = OpenRouterProvider(lambda _: 'fixture', clock=lambda: 1704092370).poll(self.router)
        readings.accept(sample, self.data)
        later = replace(sample.usage, fetched_at=1704092390, total_usage=Decimal(11), key_usage=Decimal(4))
        view = readings.accept(replace(sample, usage=later), self.data)
        self.assertTrue(view.strip.highlight)
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(any('Today (America/Edmonton): $1.00' in line.text for line in view.menu))
        restored = Readings(self.sent.append)
        same = restored.accept(replace(sample, usage=later), self.data)
        self.assertTrue(any('week $1.00*' in line.text for line in same.menu))
        midnight = replace(later, fetched_at=1704092400)
        reset = restored.accept(replace(sample, usage=midnight), self.data)
        self.assertTrue(any('Today (America/Edmonton): $0.00' in line.text for line in reset.menu))
        self.assertTrue(any('week $0.00' in line.text and 'month $0.00' in line.text for line in reset.menu))

    def test_stale_views_can_be_hidden(self) -> None:
        registry = Registry()
        registry.register(CodexProvider())
        def fail(_work: Work, done: Complete) -> None:
            done(None)

        scheduler = Scheduler(registry, fail)
        scheduler.configure(self.data)
        for _ in range(3):
            scheduler.tick(force=True)
        self.assertEqual(scheduler.views()['codex'].strip.text, '!')
        self.assertFalse(scheduler.views(show_disconnected=False))


@skipUnless(os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') == '1', 'Requires isolated Xvfb')
class TrayTests(Isolated):
    def setUp(self) -> None:
        super().setUp()
        from ai_usage_tracker import desktop
        self.desktop = desktop
        self.backend = Mock()
        self.supplier = self.enterContext(patch.object(desktop, 'get_key', return_value='fixture'))
        self.read = self.enterContext(patch('ai_usage_tracker.providers.openrouter._read', side_effect=[
            {'total_usage': '1', 'total_credits': '10'}, {'usage': '1'}]))
        self.limits = self.enterContext(patch('ai_usage_tracker.providers.codex.read_limits', return_value={
            'rateLimits': {'primary': {'windowDurationMins': 10080, 'usedPercent': 99}}}))
        self.login = self.enterContext(patch.object(desktop, 'set_login'))
        self.runtime = desktop.Desktop(backend=self.backend, deliver=self.sent.append)
        self.addCleanup(self.runtime.window.destroy)

    def test_tray_loop_polls_and_quits(self) -> None:
        from gi.repository import GLib
        config.save_config(self.data)
        self.runtime.current = config.load_config()
        self.runtime.first_launch = False
        deadline = GLib.timeout_add(4000, self.runtime.window.destroy)

        def check() -> bool:
            if self.sent and (paths.state_dir() / 'daily.json').exists():
                GLib.source_remove(deadline)
                self.runtime.tray.actions.quit()
                return False
            return True

        GLib.timeout_add(10, check)
        self.runtime.run()
        self.assertEqual(len(self.sent), 1)
        self.supplier.assert_called_once_with('environment')
        self.assertTrue((paths.state_dir() / 'key-periods.json').exists())
        self.backend.close.assert_called_once()
        self.assertGreaterEqual(self.backend.publish.call_count, 3)

    def test_transient_connection_is_not_an_accepted_poll(self) -> None:
        self.router['credential_source'] = 'keyring'
        self.assertTrue(self.runtime.test_provider('openrouter', self.data, 'temporary'))
        self.assertTrue(self.runtime.test_provider('codex', self.data, None))
        self.assertFalse(self.runtime.test_provider('codex', config.default_config(), None))
        self.limits.assert_called_once()
        self.supplier.assert_not_called()
        self.assertFalse(self.sent)
        self.assertFalse(paths.state_dir().exists())
        self.assertFalse(paths.config_path().exists())

    def test_same_config_save_invalidates_inflight_result(self) -> None:
        self.codex['enabled'] = False
        with patch.object(self.runtime.pool, 'submit') as submit, patch('ai_usage_tracker.app.GLib.idle_add') as post:
            self.runtime.apply(self.data)
            submit.call_args.args[0]()
            finish, sample = post.call_args.args
            self.assertIsNotNone(sample)
            self.runtime.apply(self.data)
            publishes = self.backend.publish.call_count
            finish(sample)
            self.assertEqual(self.backend.publish.call_count, publishes)
        self.assertFalse(paths.state_dir().exists())
        self.assertEqual(self.runtime.scheduler.views()['openrouter'].strip.text, '$--.--')
        self.login.assert_not_called()

    def test_dialog_hooks_and_explicit_startup(self) -> None:
        with patch.object(self.desktop, 'OnboardingDialog') as onboarding, \
                patch.object(self.desktop, 'SettingsDialog') as settings:
            self.runtime._onboard()
            self.runtime.settings()
            hooks = {'test_provider': self.runtime.test_provider,
                     'save_key': self.runtime._save_key, 'migrate': self.desktop.migrate}
            self.assertEqual(onboarding.call_args.kwargs, hooks)
            self.assertIsNotNone(self.runtime.updates)
            self.assertEqual(settings.call_args.kwargs, {**hooks, 'updates': self.runtime.updates,
                                                         'installer': self.runtime.installer})
        data = config.default_config()
        data['general']['launch_on_login'] = True
        self.runtime.apply(data)
        self.runtime.apply(data)
        self.login.assert_called_once_with(True)
        self.read.assert_not_called()
        self.limits.assert_not_called()

    def test_dynamic_workspace_on_activation_and_unapproved_url(self) -> None:
        self.runtime.current = self.data
        with patch.object(self.desktop, 'Gio') as gio:
            self.runtime.open_url('https://example.invalid/')
            self.router['workspace_id'] = 'example'
            self.runtime.open_url(self.desktop.ACTIVITY.url)
            launch = gio.AppInfo.launch_default_for_uri
            launch.assert_called_once()
            self.assertIn('/workspaces/example/activity?', launch.call_args.args[0])
            self.assertIn('start_date=', launch.call_args.args[0])

    def test_lock_released_after_exit(self) -> None:
        with self.desktop.instance() as first, self.desktop.instance() as second:
            self.assertTrue(first)
            self.assertFalse(second)
        with self.desktop.instance() as third:
            self.assertTrue(third)

    def test_delivery_urgency_and_timeout(self) -> None:
        from ai_usage_tracker.notifications import Alert
        with patch.object(self.desktop.subprocess, 'run') as run:
            self.desktop.notify(Alert('Test', 'Sample', critical=True))
            self.assertIn('--urgency=critical', run.call_args.args[0])
            run.side_effect = self.desktop.subprocess.TimeoutExpired('fixture', 3)
            with self.assertRaises(OSError):
                self.desktop.notify(Alert('Test', 'Sample'))

    def test_failed_save_restores_login_and_keeps_old_polls(self) -> None:
        self.data['general']['launch_on_login'] = True
        with patch.object(config, 'save_config', side_effect=PermissionError), self.assertRaises(PermissionError):
            self.runtime.apply(self.data)
        self.assertEqual([call.args for call in self.login.call_args_list], [(True,), (False,)])
        self.assertEqual(self.runtime.current, config.default_config())
        self.assertFalse(self.runtime.scheduler.views())
