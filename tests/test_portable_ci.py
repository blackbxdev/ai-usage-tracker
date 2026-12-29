import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from ai_usage_tracker.contracts import Settings, Snapshot, StripValue
from ai_usage_tracker.registry import Registry
from ai_usage_tracker.scheduler import Complete, Scheduler, Work


class SampleQuota:
    provider_id = 'sample'
    placeholder = StripValue('--%', 'Waiting')

    def poll(self, settings: Settings) -> Snapshot:
        return Snapshot(StripValue(f"{settings['remaining']}%", 'Remaining'))


class PortableScheduler(unittest.TestCase):
    def setUp(self) -> None:
        registry = Registry()
        registry.register(SampleQuota())
        self.queue: list[tuple[Work, Complete]] = []
        self.scheduler = Scheduler(registry, lambda work, done: self.queue.append((work, done)))
        self.scheduler.configure({'providers': {'sample': {
            'enabled': True, 'refresh_seconds': 60, 'remaining': 73,
        }}})
        self.scheduler.tick()
        self.work, self.done = self.queue.pop()

    def test_completed_poll_replaces_placeholder(self) -> None:
        self.assertEqual(self.scheduler.views()['sample'].strip.text, '--%')
        self.done(self.work())
        self.assertEqual(self.scheduler.views()['sample'].strip.text, '73%')

    def test_late_reading_cannot_restore_disabled_provider(self) -> None:
        reading = self.work()
        self.scheduler.configure({'providers': {}})
        self.assertFalse(self.done(reading))
        self.assertEqual(self.scheduler.views(), {})


class PortableDiscovery(unittest.TestCase):
    def test_runner_exit_status(self) -> None:
        runner = Path(__file__).resolve().parents[1] / 'tools/ci/portable.py'
        for body, expected, marker in [
            ('', 1, 'No portable tests'),
            ('pass', 0, 'Ran 1 test'),
            ("self.skipTest('fixture')", 1, 'skipped=1'),
            ('self.fail()', 1, 'failures=1'),
        ]:
            with self.subTest(body=body), TemporaryDirectory() as root:
                tests = Path(root, 'tests')
                tests.mkdir()
                (tests / '__init__.py').touch()
                (tests / 'test_linux.py').write_text('raise AssertionError', encoding='utf-8')
                if body:
                    (tests / 'test_portable_future.py').write_text(
                        'import unittest\nclass Future(unittest.TestCase):\n'
                        f'    def test_case(self): {body}\n', encoding='utf-8',
                    )
                result = subprocess.run([sys.executable, '-IB', str(runner)], cwd=root,
                                        capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertIn(marker, result.stderr)
