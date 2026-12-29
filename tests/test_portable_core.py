import os
import subprocess
import sys
import unittest
from time import monotonic
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ai_usage_tracker import config, paths
from ai_usage_tracker.demo import SampleCodex, SampleOpenRouter, demo_config
from ai_usage_tracker.scheduler import Complete, Work


def inline(work: Work, complete: Complete) -> None:
    complete(work())


class PortableCore(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {key: str(self.home / key) for key in (
            'APPDATA', 'LOCALAPPDATA', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME')}))
        self.enterContext(patch.object(Path, 'home', return_value=self.home))

    def test_paths_are_distinct_and_lazy(self) -> None:
        roots = set()
        for platform in ('linux', 'win32', 'darwin'):
            with patch.object(sys, 'platform', platform):
                roots.update((paths.config_dir(), paths.state_dir(), paths.cache_dir()))
        self.assertEqual(len(roots), 9)
        self.assertTrue(all(p.is_relative_to(self.home) and not p.exists() for p in roots))

    def test_headless_import(self) -> None:
        subprocess.run([sys.executable, '-B', '-S', '-c', '''
import sys
for name in ('gi', 'PySide6', 'PyQt6', 'fcntl', 'pwd', 'ai_usage_tracker.ui', 'ai_usage_tracker.updates'):
    sys.modules[name] = None
from ai_usage_tracker.portable import Runtime
'''], check=True, timeout=10)

    def test_refresh_and_restart(self) -> None:
        from ai_usage_tracker.portable import Runtime
        providers = (SampleCodex(), SampleOpenRouter())
        Runtime(inline, adapters=providers).apply(demo_config())
        restarted = Runtime(inline, adapters=providers)
        restarted.tick(force=True)
        self.assertEqual({k: v.strip.text for k, v in restarted.views().items()},
                         {'codex': '74%', 'openrouter': '$42.75'})

    def test_missing_services(self) -> None:
        from ai_usage_tracker.portable import Runtime, ServiceUnavailable
        runtime = Runtime(inline)
        draft = runtime.current
        draft['general']['launch_on_login'] = True
        with self.assertRaises(ServiceUnavailable):
            runtime.apply(draft)
        with self.assertRaises(ServiceUnavailable):
            runtime.save_key('synthetic')
        self.assertFalse(paths.config_path().exists())
        self.assertFalse(runtime.current['general']['launch_on_login'])

    def test_rollback(self) -> None:
        from ai_usage_tracker.portable import Runtime, Services
        calls: list[bool] = []
        runtime = Runtime(inline, Services(set_login=calls.append))
        draft = runtime.current
        draft['general']['launch_on_login'] = True
        with patch.object(config, 'save_config', side_effect=OSError), self.assertRaises(OSError):
            runtime.apply(draft)
        self.assertEqual(calls, [True, False])

    def test_partial_login_failure(self) -> None:
        from ai_usage_tracker.portable import Runtime, Services
        calls: list[bool] = []

        def change(enabled: bool) -> None:
            calls.append(enabled)
            if enabled:
                raise OSError('partial change')

        runtime = Runtime(inline, Services(set_login=change))
        draft = runtime.current
        draft['general']['launch_on_login'] = True
        with self.assertRaisesRegex(OSError, 'partial change'):
            runtime.apply(draft)
        self.assertEqual(calls, [True, False])
        self.assertFalse(runtime.current['general']['launch_on_login'])
        self.assertFalse(paths.config_path().exists())

    def test_unchanged_router_keeps_reading_and_pending_refresh(self) -> None:
        from ai_usage_tracker.portable import Runtime
        pending: list[tuple[Work, Complete]] = []
        runtime = Runtime(lambda w, c: pending.append((w, c)), adapters=(SampleOpenRouter(),))
        runtime.apply(demo_config())
        runtime.tick()
        work, complete = pending.pop()
        self.assertTrue(complete(work()))
        runtime.tick(force=True)
        work, complete = pending.pop()
        runtime.apply(runtime.current)
        self.assertEqual(runtime.views()['openrouter'].strip.text, '$42.75')
        self.assertTrue(complete(work()))

    def test_credential_changes_reject_inflight_router(self) -> None:
        from ai_usage_tracker.portable import Runtime, Services
        pending: list[tuple[Work, Complete]] = []
        runtime = Runtime(lambda w, c: pending.append((w, c)), Services(save_key=lambda _: None),
                          adapters=(SampleOpenRouter(),))
        runtime.apply(demo_config())
        runtime.tick()
        work, complete = pending.pop()
        result = work()
        draft = runtime.current
        draft['providers']['openrouter']['credential_source'] = 'keyring'
        runtime.apply(draft)
        self.assertFalse(complete(result))
        runtime.tick()
        work, complete = pending.pop()
        result = work()
        runtime.save_key('synthetic')
        runtime.apply(runtime.current)
        self.assertFalse(complete(result))
        self.assertEqual(runtime.views()['openrouter'].strip.text, '$--.--')

    def test_native_icons(self) -> None:
        with patch.object(sys, 'platform', 'win32'):
            for path in (r'C:\icons\a.png', 'd:/My Icons/Logo.PNG'):
                draft = config.default_config()
                draft['appearance']['icon_paths']['codex'] = path
                self.assertEqual(config.validate_config(draft), draft)
            for path in (r'C:icon.png', r'\icon.png', r'\\host\share\a.png', r'\\?\C:\a.png',
                         'C:/../a.png', r'C:\icons\..\a.png', 'C:/a:stream.png', 'C:/NUL.png',
                         'C:/a.jpg', 'C:/a.png/', '/icons/a.png'):
                self.assertFalse(config.valid_icon_path(path), path)
        with patch.object(sys, 'platform', 'linux'):
            self.assertTrue(config.valid_icon_path('/icons/a.png'))
            for path in (r'C:\icons\a.png', 'C:/a.png', '//host/a.png', '/icons/../a.png'):
                self.assertFalse(config.valid_icon_path(path), path)

    def test_directory_rejected(self) -> None:
        paths.config_path().mkdir(parents=True)
        with self.assertRaises(config.ConfigError):
            config.load_config()

    def test_pipe_frames(self) -> None:
        from ai_usage_tracker.providers.codex_stdio import _pipe_chunks, _decode, CodexError
        reader, writer = os.pipe()
        with os.fdopen(reader, 'rb', buffering=0) as source:
            with os.fdopen(writer, 'wb') as target:
                target.write(b'{"id":1}\n{"id":2}\n')
            deadline = monotonic() + 5
            frames = _decode(_pipe_chunks(source.fileno(), deadline), deadline)
            self.assertEqual([next(frames), next(frames)], [{'id': 1}, {'id': 2}])
            with self.assertRaises(CodexError):
                next(frames)

    def test_keyring_failure_preserves_other_provider(self) -> None:
        from ai_usage_tracker.portable import Runtime, Services
        from ai_usage_tracker.providers.openrouter import OpenRouterProvider
        services = Services()
        runtime = Runtime(inline, services, adapters=(SampleCodex(), OpenRouterProvider(services.key)))
        draft = demo_config()
        draft['providers']['openrouter']['credential_source'] = 'keyring'
        runtime.apply(draft)
        for _ in range(3):
            runtime.tick(force=True)
        self.assertEqual(runtime.views()['codex'].strip.text, '74%')
        self.assertIn('!', runtime.views()['openrouter'].strip.text)

    def test_close_retires_pending(self) -> None:
        from ai_usage_tracker.portable import Runtime
        pending: list[tuple[Work, Complete]] = []
        runtime = Runtime(lambda w, c: pending.append((w, c)), adapters=(SampleCodex(),))
        runtime.apply(demo_config())
        runtime.tick()
        work, complete = pending.pop()
        result = work()
        runtime.close()
        self.assertFalse(complete(result))
        self.assertEqual(runtime.views(), {})

    def test_vault_refresh_persists_only_usage(self) -> None:
        from ai_usage_tracker.portable import Runtime, Services
        from ai_usage_tracker.providers.openrouter import DASHBOARD
        urls: list[str] = []
        runtime = Runtime(inline, Services(load_key=lambda: 'synthetic-value', open_url=urls.append))
        draft = runtime.current
        draft['providers']['openrouter'].update(enabled=True, credential_source='keyring')
        runtime.apply(draft)
        with patch('ai_usage_tracker.providers.openrouter._read', side_effect=[
                {'total_credits': '50', 'total_usage': '7.25'}, {'usage': '2'}]):
            runtime.tick()
        self.assertEqual(runtime.views()['openrouter'].strip.text, '$42.75')
        runtime.open_url('https://example.invalid')
        runtime.open_url(DASHBOARD.url)
        self.assertEqual(urls, [DASHBOARD.url])
        self.assertTrue(list(paths.state_dir().glob('*.json')))
        for path in self.home.rglob('*.json'):
            self.assertNotIn('synthetic-value', path.read_text(encoding='utf-8'))
