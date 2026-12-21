from __future__ import annotations

import fcntl
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from . import config, migration
from .app import Runtime
from .contracts import Snapshot
from .notifications import Alert
from .paths import cache_dir
from .providers.codex import CodexProvider
from .providers.claude import ClaudeProvider, ClaudeSnapshot
from .analytics.claude import display
from .providers.openrouter import ACTIVITY, DASHBOARD, OpenRouterProvider, activity_url
from .readings import LocalTime, Readings
from .ui import OnboardingDialog, SettingsDialog
from .ui.indicator import Actions, AyatanaBackend, Backend, Indicator
from .updates.controller import Controller
from .updates.installer import InstallerBridge, ManagedInstall
from .updates.helper import Independent
from .updates.dependencies import configured
from .updates.probe import load_panel
from gi.repository import Gio, GLib, Gtk


@contextmanager
def instance() -> Iterator[bool]:
    directory = cache_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / 'instance.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def notify(alert: Alert) -> None:
    urgency = 'critical' if alert.critical else 'normal'
    try:
        subprocess.run(['/usr/bin/notify-send', '--app-name=AI Usage Tracker', f'--urgency={urgency}',
                        alert.title, alert.body], timeout=3, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.SubprocessError:
        raise OSError('Notification delivery failed') from None


def get_key(source: str) -> str:
    from . import credentials
    return credentials.get_key(source)


def save_key(value: str) -> None:
    from . import credentials
    credentials.save_key(value)


def migrate() -> dict[str, object]:
    return dict(config.validate_config(migration.migrate_settings()))


def set_login(enabled: bool) -> None:
    from . import startup
    startup.set_login(enabled)


class StartupError(RuntimeError):
    pass


class Desktop(Runtime):
    def __init__(self, *, backend: Backend | None = None, deliver: Callable[[Alert], None] = notify,
                 managed: ManagedInstall | Independent | None = None) -> None:
        self.router = OpenRouterProvider(get_key)
        panel = None
        if isinstance(managed, Independent):
            try:
                deps = configured(managed.root)
            except (ValueError, OSError) as exc:
                raise StartupError('Check the managed dependency record and migration backups.') from exc
            try:
                panel = load_panel(deps)
            except (ImportError, ValueError, OSError, GLib.Error, AttributeError, RuntimeError) as exc:
                raise StartupError('Check the managed Ayatana typelib, libraries and permissions.') from exc
            try:
                self.codex = CodexProvider(deps.codex(), search_path=deps.bins)
            except (ValueError, OSError) as exc:
                raise StartupError('Check the managed Codex executable and directory permissions.') from exc
        else:
            self.codex = CodexProvider()
        super().__init__(adapters=(self.router, self.codex, ClaudeProvider()))
        self.claude_deadline = float('inf')
        self.deliver = deliver
        self.readings: Readings | None = None
        self.dialog: SettingsDialog | None = None
        self.updates = Controller(deliver, lambda url: Gio.AppInfo.launch_default_for_uri(url, None))
        self.installer = InstallerBridge(self.updates, managed)
        actions = Actions(lambda: self.scheduler.tick(force=True), self.settings, self.window.destroy, self.open_url,
                          updates=self.updates, analytics=self.open_analytics)
        if backend is None:
            try:
                backend = AyatanaBackend(panel)
            except (ImportError, ValueError, OSError, GLib.Error, AttributeError, RuntimeError) as exc:
                raise StartupError('Check Ayatana indicator support and the graphical session.') from exc
        self.tray = Indicator(actions, backend=backend, approved_urls={'openrouter': {ACTIVITY.url, DASHBOARD.url}})

    def open_url(self, url: str) -> None:
        if not self.current['providers']['openrouter']['enabled'] or self.closed:
            return
        if url == ACTIVITY.url:
            url = activity_url(str(self.current['general']['timezone']),
                               self.current['providers']['openrouter']['workspace_id'])
        elif url != DASHBOARD.url:
            return
        Gio.AppInfo.launch_default_for_uri(url, None)

    def test_provider(self, provider_id: str, draft_config: config.Document | config.Config,
                      transient_key_or_none: str | None) -> bool:
        if self.closed:
            return False
        try:
            providers = config.validate_config(draft_config)['providers']
            if provider_id == 'openrouter' and providers['openrouter']['enabled']:
                prefs = providers['openrouter']
                adapter = self.router
                if transient_key_or_none is not None:
                    if prefs['credential_source'] != 'keyring':
                        return False
                    adapter = OpenRouterProvider(lambda _: transient_key_or_none)
                adapter.poll(prefs)
            elif provider_id == 'codex' and providers['codex']['enabled']:
                self.codex.poll(providers['codex'])
            else:
                return False
        except Exception:
            return False
        return True

    def _retire_router(self) -> None:
        self.scheduler.configure({'providers': {k: v for k, v in self.current['providers'].items() if k != 'openrouter'}})

    def _save_key(self, value: str) -> None:
        save_key(value)
        router = self.current['providers']['openrouter']
        if self.closed or not router['enabled'] or router['credential_source'] != 'keyring':
            return
        self._retire_router()
        self.scheduler.configure(self.current)
        self.analytics.invalidate('openrouter')
        self._refresh_views()

    def _monitor_claude(self, enabled: bool) -> None:
        saved = config.load_config()
        if self.closed or saved != self.current:
            raise config.ConfigError('Reopen settings before connecting')
        saved['providers']['claude']['enabled'] = enabled
        self.apply(saved)

    def _onboard(self) -> OnboardingDialog:
        dialog = OnboardingDialog(dict(self.current), lambda data: self.apply(data, import_usage=dialog.imported),
                                  {}, test_provider=self.test_provider, save_key=self._save_key, migrate=migrate)
        dialog.bind_claude(self._monitor_claude)
        return dialog

    def settings(self) -> SettingsDialog:
        if self.dialog is None:
            dialog = SettingsDialog(dict(self.current), lambda data: self.apply(data, import_usage=dialog.imported),
                                    test_provider=self.test_provider, save_key=self._save_key, migrate=migrate,
                                    updates=self.updates, installer=self.installer)
            dialog.bind_claude(self._monitor_claude)
            self.dialog = dialog
            self.dialog.connect('destroy', self._dialog_closed)
            self.dialog.show_all()
        else:
            self.dialog.present()
        return self.dialog

    def _dialog_closed(self, _dialog: Gtk.Dialog) -> None:
        self.dialog = None

    def apply(self, data: config.Document | config.Config, *, import_usage: bool = False) -> None:
        checked = config.validate_config(data)
        old = bool(self.current['general']['launch_on_login'])
        new = bool(checked['general']['launch_on_login'])
        if old != new:
            set_login(new)
        try:
            config.save_config(checked)
        except (OSError, config.ConfigError):
            if old != new:
                set_login(old)
            raise
        if import_usage is True:
            try:
                created = migration.migrate_usage(opt_in=True)
            except (OSError, config.ConfigError):
                print('Settings saved, but Lens usage import did not finish.', file=sys.stderr)
            else:
                if self.readings is not None:
                    for name in created:
                        self.readings.totals.records.pop(name, None)
        if not checked['providers']['openrouter']['enabled']:
            self.readings = None
        if any(self.current['general'][key] != checked['general'][key] for key in ('timezone', 'time_format')):
            self.scheduler.reformat('codex', LocalTime(checked).codex_menu)
        self.current = checked
        if not checked['providers']['claude']['enabled']:
            self.analytics.claude.current = None
        self.scheduler.reformat('claude', lambda _: display(self.analytics.claude.current, checked, self.analytics.clock()))
        self.first_launch = False
        # Even unchanged JSON can accompany a new key. Retire pending reads before polling again.
        self._retire_router()
        self._activate()

    def _accept(self, sample: Snapshot) -> Snapshot:
        if isinstance(sample, ClaudeSnapshot):
            now = self.analytics.clock()
            obs = sample.observation
            self.claude_deadline = obs.deadline(now) if obs else float('inf')
            for alert in self.analytics.claude.accept(obs, self.current, now):
                try:
                    self.deliver(alert)
                except (OSError, RuntimeError):
                    print('Claude notification delivery failed.', file=sys.stderr)
            return display(obs, self.current, now)
        if self.readings is None:
            self.readings = Readings(self.deliver)
        view = self.readings.accept(sample, self.current)
        super()._accept(sample)
        return view

    def _tick(self) -> bool:
        now = self.analytics.clock()
        if now >= self.claude_deadline:
            obs = self.analytics.claude.current
            self.claude_deadline = obs.deadline(now) if obs else float('inf')
            self.scheduler.reformat('claude', lambda _: display(obs, self.current, now))
            self._draw()
        return super()._tick()

    def _draw(self) -> None:
        show = bool(self.current['general']['show_disconnected'])
        self.tray.update(self.scheduler.views(show_disconnected=show), self.current)

    def _stop(self, window: Gtk.Window) -> None:
        super()._stop(window)
        if self.dialog is not None:
            self.dialog.destroy()
        self.tray.close()
