from collections.abc import Callable, Iterable
from contextlib import ExitStack, suppress
from copy import deepcopy
from dataclasses import dataclass
from typing import Never

from . import config, credentials
from .analytics import Analytics
from .analytics.claude import display
from .contracts import Provider, Snapshot
from .notifications import Alert
from .paths import config_path
from .providers.claude import ClaudeProvider, ClaudeSnapshot
from .providers.codex import CodexProvider
from .providers.openrouter import ACTIVITY, DASHBOARD, OpenRouterProvider, activity_url
from .readings import LocalTime, Readings
from .registry import Registry
from .scheduler import Dispatch, Scheduler


class ServiceUnavailable(OSError):
    pass


def _missing(*_: str | bool | Alert) -> Never:
    raise ServiceUnavailable('Desktop service unavailable')


class LoginTransaction:
    def __init__(self, undo: Callable[[], None], commit: Callable[[], None]) -> None:
        self._undo = undo
        self._commit = commit
        self._pending = True

    def __call__(self) -> None:
        if self._pending:
            self._pending = False
            self._undo()

    def commit(self) -> None:
        if self._pending:
            self._pending = False
            self._commit()


@dataclass(frozen=True, slots=True, kw_only=True)
class Services:
    load_key: Callable[[], str] = _missing
    save_key: Callable[[str], None] = _missing
    set_login: Callable[[bool], None] = _missing
    # Return an undo for this change only; a failed change must leave login intact.
    change_login: Callable[[bool], Callable[[], None]] | None = None
    notify: Callable[[Alert], None] = _missing
    open_url: Callable[[str], None] = _missing

    def key(self, source: str) -> str:
        if source == 'environment':
            return credentials.get_key(source)
        if source == 'keyring':
            return credentials._validated(self.load_key())
        raise credentials.CredentialError('Unknown key source')


class Runtime:
    def __init__(self, dispatch: Dispatch, services: Services = Services(), *,
                 adapters: Iterable[Provider] | None = None) -> None:
        self.services = services
        self.first_launch = not config_path().exists()
        self._current = config.load_config()
        self.closed = False
        self.analytics = Analytics()
        self._readings = Readings(self._notify)
        self.registry = Registry()
        if adapters is None:
            adapters = (OpenRouterProvider(services.key), CodexProvider(), ClaudeProvider())
        for adapter in adapters:
            self.registry.register(adapter)
        self.scheduler = Scheduler(self.registry, dispatch, accept=self._accept, on_failure=self._failed)
        self.scheduler.configure(self._current)

    @property
    def current(self) -> config.Config:
        return deepcopy(self._current)

    def _notify(self, alert: Alert) -> None:
        try:
            self.services.notify(alert)
        except (RuntimeError, OSError):
            raise ServiceUnavailable('Notification failed') from None

    def _failed(self, key: str) -> None:
        if key == 'openrouter' or key == 'codex':
            self.analytics.invalidate(key)

    def _accept(self, sample: Snapshot) -> Snapshot:
        if isinstance(sample, ClaudeSnapshot):
            now = self.analytics.clock()
            for alert in self.analytics.claude.accept(sample.observation, self._current, now):
                with suppress(ServiceUnavailable):
                    self._notify(alert)
            return display(sample.observation, self._current, now)
        view = self._readings.accept(sample, self._current)
        self.analytics.accept(sample)
        return view

    def tick(self, *, force: bool = False) -> None:
        if not self.closed:
            self.scheduler.tick(force=force)

    def views(self) -> dict[str, Snapshot]:
        self.scheduler.reformat('claude', lambda _: display(
            self.analytics.claude.current, self._current, self.analytics.clock()))
        return self.scheduler.views(show_disconnected=bool(self._current['general']['show_disconnected']))

    def close(self) -> None:
        self.closed = True
        self.scheduler.configure({})

    def _retire_router(self) -> None:
        self.scheduler.configure({'providers': {k: v for k, v in self._current['providers'].items()
                                                if k != 'openrouter'}})

    def save_key(self, value: str) -> None:
        if self.closed:
            raise ServiceUnavailable('Runtime closed')
        checked = credentials._validated(value)
        try:
            self.services.save_key(checked)
        except (OSError, RuntimeError):
            raise ServiceUnavailable('Key storage unavailable') from None
        router = self._current['providers']['openrouter']
        if router['enabled'] and router['credential_source'] == 'keyring':
            self._retire_router()
            self.scheduler.configure(self._current)
            self.analytics.invalidate('openrouter')

    def apply(self, draft: config.Config | config.Document) -> None:
        if self.closed:
            raise ServiceUnavailable('Runtime closed')
        checked = config.validate_config(draft)
        old = bool(self._current['general']['launch_on_login'])
        new = bool(checked['general']['launch_on_login'])
        undo = None
        with ExitStack() as rollback:
            if old != new:
                if self.services.change_login is not None:
                    undo = self.services.change_login(new)
                    rollback.callback(undo)
                else:
                    # Legacy setters can fail after partially applying the change.
                    rollback.callback(self.services.set_login, old)
                    self.services.set_login(new)
            config.save_config(checked)
            rollback.pop_all()
        if isinstance(undo, LoginTransaction):
            undo.commit()
        for key in ('openrouter', 'codex'):
            before, after = self._current['providers'][key], checked['providers'][key]
            if (before['enabled'] and not after['enabled'] or any(
                    before.get(k) != after.get(k) for k in ('credential_source', 'workspace_id'))):
                self._failed(key)
        if not checked['providers']['claude']['enabled']:
            self.analytics.claude.current = None
        if not checked['providers']['openrouter']['enabled']:
            self._readings = Readings(self._notify)
        self._current = checked
        self.first_launch = False
        self.scheduler.configure(checked)
        self.scheduler.reformat('codex', LocalTime(checked).codex_menu)

    def open_url(self, url: str) -> None:
        router = self._current['providers']['openrouter']
        if self.closed or not router['enabled']:
            return
        if url == ACTIVITY.url:
            url = activity_url(str(self._current['general']['timezone']), router['workspace_id'])
        elif url != DASHBOARD.url:
            return
        self.services.open_url(url)
