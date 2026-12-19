"""Offline provider lifecycle with deterministic worker and owner queues."""

from unittest import TestCase

from ai_usage_tracker.contracts import LinkAction, MenuLine, Settings, Snapshot, StripValue
from ai_usage_tracker.registry import Registry
from ai_usage_tracker.scheduler import Complete, Scheduler, Work


class Fake:
    placeholder = StripValue('--', 'Waiting')

    def __init__(self, provider_id: str) -> None:
        self.provider_id = provider_id
        self.calls = 0
        self.fail = False

    def poll(self, settings: Settings) -> Snapshot:
        self.calls += 1
        if self.fail:
            raise RuntimeError('private detail')
        return Snapshot(
            StripValue(str(settings['metric']), 'Sample', highlight=True),
            (MenuLine('Sample count'),),
            (LinkAction('View', 'https://example.invalid/'),),
        )


class ArchitectureTests(TestCase):
    def setUp(self) -> None:
        self.now = 0
        self.queue: list[tuple[Work, Complete]] = []
        self.fast = Fake('third')
        self.slow = Fake('codex')
        self.off = Fake('openrouter')
        self.registry = Registry()
        for provider in (self.off, self.slow, self.fast):
            self.registry.register(provider)
        self.options: dict[str, object] = dict(enabled=True, refresh_seconds=5, metric='A')
        self.config = {
            'version': 1,
            'appearance': {'order': ['third', 'openrouter', 'third']},
            'providers': {
                'openrouter': {'enabled': False, 'refresh_seconds': 30},
                'codex': {'enabled': True, 'refresh_seconds': 600, 'metric': 'weekly'},
                'third': self.options,
            },
            'advanced': {'stale_after_failures': 2},
        }
        self.scheduler = Scheduler(self.registry, self.enqueue, clock=lambda: self.now)
        self.scheduler.configure(self.config)

    def enqueue(self, work: Work, complete: Complete) -> None:
        self.queue.append((work, complete))

    def finish(self, index: int = 0) -> None:
        work, complete = self.queue.pop(index)
        complete(work())

    def test_duplicate_registration_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.registry.register(Fake('third'))

    def test_order_and_generic_view_omit_disabled(self) -> None:
        self.scheduler.tick()
        while self.queue:
            self.finish()
        views = self.scheduler.views()
        self.assertEqual(list(views), ['third', 'codex'])
        self.assertEqual(self.off.calls, 0)
        self.assertTrue(views['third'].strip.highlight)
        self.assertEqual(views['third'].menu, (MenuLine('Sample count'),))
        self.assertEqual(views['third'].links[0].label, 'View')

    def test_pending_slow_poll_does_not_block_or_duplicate(self) -> None:
        self.scheduler.tick()
        self.finish()
        self.now = 4
        self.scheduler.tick()
        self.assertEqual(len(self.queue), 1)
        self.now = 5
        self.scheduler.tick()
        self.finish(1)
        self.assertEqual(self.fast.calls, 2)
        self.now = 600
        self.scheduler.tick()
        self.assertEqual(len(self.queue), 2)

    def test_transient_failure_staleness_and_recovery(self) -> None:
        self.scheduler.tick()
        self.finish()
        self.finish()
        self.fast.fail = True
        for self.now, expected in [(5, 'A'), (10, '!')]:
            self.scheduler.tick()
            self.finish()
            views = self.scheduler.views()
            self.assertEqual(views['third'].strip.text, expected)
            self.assertEqual(views['third'].menu, (MenuLine('Refresh failed'),))
            self.assertEqual(views['codex'].strip.text, 'weekly')
        self.fast.fail = False
        self.now = 15
        self.scheduler.tick()
        self.finish()
        self.assertEqual(self.scheduler.views()['third'].strip.text, 'A')

    def test_old_completion_cannot_replace_new_settings(self) -> None:
        self.scheduler.tick()
        work, complete = self.queue.pop(0)
        self.options['metric'] = 'B'
        old = work()
        if old is None:
            self.fail('Expected a successful sample')
        self.assertEqual(old.strip.text, 'A')
        self.scheduler.configure(self.config)
        self.scheduler.tick()
        self.finish(1)
        complete(old)
        self.assertEqual(self.scheduler.views()['third'].strip.text, 'B')
        self.assertEqual(len(self.queue), 1)

    def test_disabled_then_reenabled_rejects_old_failure(self) -> None:
        self.scheduler.tick()
        _, complete = self.queue.pop(0)
        self.options['enabled'] = False
        self.scheduler.configure(self.config)
        self.assertNotIn('third', self.scheduler.views())
        self.options['enabled'] = True
        self.scheduler.configure(self.config)
        self.scheduler.tick()
        complete(None)
        self.assertEqual(self.scheduler.views()['third'], Snapshot(self.fast.placeholder))

    def test_queued_work_skips_disabled_provider(self) -> None:
        self.scheduler.tick()
        self.scheduler.configure({'version': 1, 'providers': {}})
        while self.queue:
            self.finish()
        self.assertEqual((self.fast.calls, self.slow.calls), (0, 0))
        self.assertEqual(self.scheduler.views(), {})

    def test_duplicate_completion_cannot_clear_forced_refresh(self) -> None:
        self.scheduler.tick()
        _, complete = self.queue[0]
        self.finish()
        self.scheduler.tick(force=True)
        complete(None)
        self.scheduler.tick(force=True)
        self.assertEqual(len(self.queue), 2)
        self.assertEqual(self.scheduler.views()['third'].menu, (MenuLine('Sample count'),))

    def test_invalid_interval_does_not_replace_schedule(self) -> None:
        self.options['refresh_seconds'] = 0
        with self.assertRaises(ValueError):
            self.scheduler.configure(self.config)
        self.scheduler.tick()
        self.assertEqual(len(self.queue), 2)
