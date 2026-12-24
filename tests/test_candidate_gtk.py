import hashlib
import io
import json
import os
import tarfile
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from ai_usage_tracker.updates import verification
from ai_usage_tracker.updates.checker import Release
from tests.test_architecture_runtime import Isolated
from tests.test_update_transaction import Service
from tests.test_update_verification import archive

OLD, NEW, LATER = 'v2.3.0', 'v2.3.1', 'v2.4.0'


class FakeService(Service):
    def clean(self, directory: Path, tag: str) -> bool:
        return (directory / 'payload').read_bytes() == (b'test' if tag == NEW else OLD.encode())


@skipUnless(os.environ.get('AI_USAGE_TRACKER_TEST_XVFB') == '1', 'Requires isolated Xvfb')
class CandidateGTK(Isolated):
    def wait(self, ready: Callable[[], bool]) -> None:
        from gi.repository import GLib
        context = GLib.MainContext.default()
        deadline = GLib.get_monotonic_time() + 5_000_000
        wake = GLib.timeout_add(5100, lambda: True)
        try:
            while not ready():
                self.assertLess(GLib.get_monotonic_time(), deadline)
                context.iteration(True)
        finally:
            GLib.source_remove(wake)

    def test_demo_button_and_accepted_samples(self) -> None:
        from ai_usage_tracker.app import Runtime
        app = Runtime(demo=True)
        self.addCleanup(app.window.destroy)
        app._activate()
        app.analytics_button.clicked()
        self.wait(lambda: bool(app.analytics.router and app.analytics.codex))
        self.assertEqual(app.analytics.router[-1].balance, 42.75)
        self.assertEqual(app.analytics.codex[-1].weekly, 74)
        self.assertFalse(app.analytics.path.exists())
        self.assertFalse(app.analytics_window.links[0].get_sensitive())
        self.assertIn('Burn rate:', app.details.get_text())

    def test_banked_resets_follow_current_codex_poll(self) -> None:
        from ai_usage_tracker.desktop import Desktop
        from gi.repository import Gtk

        self.router['enabled'] = False
        self.data['updates']['automatic'] = False
        app = Desktop(backend=Mock(), deliver=self.sent.append)
        self.addCleanup(app.window.destroy)
        limits = {'primary': {'windowDurationMins': 10080, 'usedPercent': 26, 'resetsAt': 1900000000},
                  'credits': {'balance': '99'}}
        read = self.enterContext(patch('ai_usage_tracker.providers.codex.read_limits'))
        read.side_effect = [{'rateLimits': limits, 'rateLimitResetCredits': {'availableCount': 2}},
                            OSError(), {'rateLimits': limits, 'rateLimitResetCredits': {'availableCount': 0}},
                            {'rateLimits': limits}]
        app.apply(self.data)
        app.open_analytics()
        window = app.analytics_window
        assert window is not None

        def menu_labels() -> list[str]:
            menu = app.tray.menu
            assert menu is not None
            return [item.get_label() or '' for item in menu.get_children()]

        def check(value: str, balance: str = '99') -> None:
            for page in (window.pages[0], window.pages[2]):
                labels = [w.get_text() for w in page.get_children() if isinstance(w, Gtk.Label)]
                self.assertIn(f'Codex credits: {balance}', labels)
                self.assertEqual([s for s in labels if s.startswith('Banked')],
                                 [f'Banked reset credits: {value}'])
            self.assertEqual([s for s in menu_labels() if s.startswith('Banked')],
                             [] if value == 'unavailable' else [f'Banked reset credits: {value}'])

        self.wait(lambda: bool(app.analytics.codex))
        check('2')
        self.assertEqual(len(json.loads(app.analytics.path.read_text())['codex'][0]), 3)
        app.scheduler.tick(force=True)
        self.wait(lambda: any('Stale' in label for label in menu_labels()))
        check('unavailable', 'unavailable')
        for expected in ('0', 'unavailable'):
            last = app.analytics.codex[-1]
            app.scheduler.tick(force=True)
            self.wait(lambda: app.analytics.codex[-1] != last)
            check(expected)
        self.codex['enabled'] = False
        app.apply(self.data)
        for page in (window.pages[0], window.pages[2]):
            self.assertIn('Codex is disabled.', [w.get_text() for w in page.get_children() if isinstance(w, Gtk.Label)])

    def test_panel_analytics_refresh_and_cleanup(self) -> None:
        from ai_usage_tracker.desktop import Desktop
        self.enterContext(patch('ai_usage_tracker.desktop.get_key', return_value='fixture'))
        app = Desktop(backend=Mock(), deliver=self.sent.append)
        self.addCleanup(app.window.destroy)
        self.codex['enabled'] = False
        with patch('ai_usage_tracker.providers.openrouter._read', side_effect=[
                    {'total_usage': '1', 'total_credits': '10'}, {'usage': '1'}]):
            app.apply(self.data)
            next(item for item in app.tray.menu.get_children() if item.get_label() == 'Open Analytics').activate()
            window = app.analytics_window
            self.wait(lambda: bool(app.analytics.router))
        self.assertTrue(app.analytics.path.exists())
        self.assertIn('$9.00', window.pages[0].get_children()[0].get_text())
        self.assertTrue(any('OpenRouter balance: $9' in (item.get_label() or '')
                            for item in app.tray.menu.get_children()))
        app.open_analytics()
        self.assertIs(window, app.analytics_window)
        self.router['enabled'] = False
        app.apply(self.data)
        self.assertFalse(window.links[0].get_sensitive())
        app.window.destroy()
        self.assertIsNone(app.analytics_window)

    def prepare(self, *, managed: bool = True, pinned: bool = True, corrupt: bool = False) -> None:
        from ai_usage_tracker.desktop import Desktop
        from ai_usage_tracker.updates.installer import ManagedInstall
        self.root = Path(self.enterContext(TemporaryDirectory()))
        releases = self.root / 'releases'
        releases.mkdir(0o700)
        (releases / OLD).mkdir(0o700)
        (releases / OLD / 'payload').write_text(OLD)
        self.current = self.root / 'current'
        self.current.symlink_to('releases/' + OLD)
        self.service = FakeService(self.root)
        signer = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
        if pinned:
            pin = signer.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
            self.enterContext(patch.object(verification, '_PUBLIC_KEY', pin))
        data = archive(('payload', tarfile.REGTYPE))
        name = f'ai-usage-tracker-{NEW}.tar'
        raw = json.dumps(dict(repository='blackbxdev/ai-usage-tracker', tag=NEW, artifact=name,
                              size=len(data), sha256=hashlib.sha256(data).hexdigest())).encode()
        self.stream = io.BytesIO(data[:-1] + b'x' if corrupt else data)
        self.source = Mock(return_value=verification.ReleaseBundle(raw, signer.sign(raw), name, self.stream))
        adapter = ManagedInstall(self.root, self.service, self.source) if managed else None
        self.app = Desktop(backend=Mock(), deliver=self.sent.append, managed=adapter)
        self.addCleanup(self.app.window.destroy)
        self.page = self.app.settings().updates_page
        self.fetch = self.enterContext(patch('ai_usage_tracker.updates.checker.fetch_latest',
                                             return_value=Release(NEW, '# Sample', '')))
        self.page.check.clicked()
        self.wait(lambda: self.app.updates.snapshot()['latest'] == NEW)

    def confirm(self) -> None:
        from gi.repository import Gtk
        self.page.install.clicked()
        self.assertIn(NEW, self.page.confirmation.props.text)
        self.page.confirmation.response(Gtk.ResponseType.ACCEPT)
        self.assertFalse(self.page.check.get_sensitive())
        self.assertFalse(self.app.installer.start(NEW))
        self.app.updates.check_now()
        self.wait(lambda: not self.app.installer.snapshot().busy)
        self.fetch.assert_called_once()
        self.source.assert_called_once_with(NEW)
        self.assertTrue(self.stream.closed)

    def test_cancel_then_verified_switch(self) -> None:
        self.prepare()
        from gi.repository import Gtk
        self.page.install.clicked()
        self.page.confirmation.response(Gtk.ResponseType.CANCEL)
        self.source.assert_not_called()
        self.assertFalse(self.app.installer.start(LATER))
        self.confirm()
        self.assertEqual(self.current.readlink().name, NEW)
        self.assertEqual(self.service.starts, [NEW])
        self.assertIn('installed', self.page.history.get_text())
        self.assertIn(f'Installed: {NEW[1:]}', self.page.versions.get_text())
        self.assertNotIn('manual', self.page.progress.get_text())
        self.assertFalse(self.page.install.get_visible())

    def test_changed_target_invalidates_confirmation(self) -> None:
        self.prepare()
        self.page.install.clicked()
        self.assertIsNotNone(self.page.confirmation)
        self.fetch.return_value = Release(LATER, 'Different release', '')
        self.app.updates.check_now()
        self.wait(lambda: self.app.updates.snapshot()['latest'] == LATER)
        self.assertIsNone(self.page.confirmation)
        self.assertFalse(self.app.installer.start(NEW))
        self.source.assert_not_called()

    def test_dirty_install_rejected_before_artifact(self) -> None:
        self.prepare()
        from gi.repository import Gtk
        (self.current / 'payload').write_text('dirty')
        self.page.install.clicked()
        self.page.confirmation.response(Gtk.ResponseType.ACCEPT)
        self.wait(lambda: not self.app.installer.snapshot().busy)
        self.assertIn('manual', self.page.progress.get_text())
        self.source.assert_not_called()
        self.assertEqual(self.service.stops, 0)

    def test_failed_restart_restores_old(self) -> None:
        self.prepare()
        self.service.fail.add(NEW)
        self.confirm()
        self.assertEqual(self.current.readlink().name, OLD)
        self.assertEqual(self.service.starts, [NEW, OLD])
        self.assertIn('Restored', self.page.progress.get_text())

    def test_corrupt_artifact_never_switches(self) -> None:
        self.prepare(corrupt=True)
        self.confirm()
        self.assertFalse((self.root / 'releases' / NEW).exists())
        self.assertEqual(self.service.stops, 0)
        self.assertIn('manual', self.page.progress.get_text())

    def manual_only(self) -> None:
        self.assertFalse(self.page.install.get_visible())
        self.assertIn('manual', self.page.progress.get_text())
        self.assertFalse(self.app.installer.start(NEW))
        self.source.assert_not_called()

    def test_checkout_even_with_pin(self) -> None:
        self.prepare(managed=False)
        self.manual_only()

    def test_managed_without_pin(self) -> None:
        self.prepare(pinned=False)
        self.manual_only()
