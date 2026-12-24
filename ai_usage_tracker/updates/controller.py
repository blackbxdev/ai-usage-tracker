import time
from math import ceil
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import TypedDict

from gi.repository import GLib

from .. import config
from ..notifications import Alert
from .state import DAY, State, load
from .versions import order, parse

type Callback = Callable[[], None]


class Snapshot(TypedDict):
    beta_unavailable: bool
    channel: str
    commit: str
    installed: str
    latest: str
    notes: str
    url: str
    status: str
    last_checked: int | None
    available: bool
    can_check: bool
    can_remind: bool
    retry_at: int | None


class Controller:
    def __init__(self, notify: Callable[[Alert], None], launch: Callable[[str], None], *,
                 clock: Callable[[], float] = time.time, monotonic: Callable[[], float] = time.monotonic) -> None:
        from ..version import VERSION

        self._installed = VERSION
        self._version = order('v' + VERSION)
        self._beta = False
        self._epoch = 0
        self._clock = clock
        self._monotonic = monotonic
        self._start = monotonic() + 60
        self._notify = notify
        self._launch = launch
        cached = load(parse)
        self._state = cached.adjusted(int(clock()))
        if cached != self._state:
            self._state.save()
        self._expired = 0
        self._retry = monotonic() + max(0, self._state.retry_at - clock())
        self._cooling = self._retry_at() is not None
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='updates')
        self._listeners: set[Callback] = set()
        self._closed = False
        self._busy = False
        self._installing = False
        self._automatic = False
        self._alerts = False
        self._interval = DAY
        self._generation = 0

    def configure(self, data: config.Config) -> None:
        prefs = data['updates']
        if self._automatic and not prefs['automatic']:
            self._generation += 1
        self._automatic = prefs['automatic']
        self._alerts = prefs['notify'] and data['notifications']['enabled']
        beta = prefs.get('channel') == 'beta'
        self._interval = (prefs.get('beta_hours', 1) if beta else prefs['interval_hours']) * 3600
        if beta != self._beta:
            self._beta = beta
            self._epoch += 1
            self._state = load(order if beta else parse, beta).adjusted(int(self._clock()))
            self._retry = self._monotonic() + max(0, self._state.retry_at - self._clock())
            self._expired = 0
            self._changed()

    def subscribe(self, callback: Callback) -> Callback:
        if not self._closed:
            self._listeners.add(callback)
        return lambda: self._listeners.discard(callback)

    def _changed(self) -> None:
        self._cooling = self._retry_at() is not None
        for listener in tuple(self._listeners):
            if listener in self._listeners:
                listener()

    def _newer(self) -> bool:
        return bool(self._state.tag) and order(self._state.tag) > self._version

    def _retry_at(self) -> int | None:
        if not self._state.retry_at:
            return None
        now = self._clock()
        remaining = self._retry - self._monotonic()
        if remaining > 0:
            return max(self._state.retry_at, ceil(now + remaining))
        return self._state.retry_at if now < self._state.retry_at else None

    def snapshot(self) -> Snapshot:
        state = self._state
        newer = self._newer()
        skipped = newer and state.skipped == state.tag
        deferred = newer and state.remind_at > self._clock()
        available = newer and not skipped and not deferred and not self._installing
        can_remind = available and not self._closed and not self._busy and state.reminded != state.tag
        retry_at = self._retry_at()
        status = 'available' if newer else 'current'
        if self._busy:
            status = 'busy'
        elif skipped:
            status = 'skipped'
        elif deferred:
            status = 'deferred'
        elif state.retry_at:
            status = 'offline'
        elif not state.tag:
            status = 'idle'
        url = f'https://github.com/blackbxdev/ai-usage-tracker/releases/tag/{state.tag}' if state.tag else ''
        if state.commit:
            url = f'https://github.com/blackbxdev/ai-usage-tracker/commit/{state.commit}'
        return Snapshot(installed=self._installed, latest=state.tag, notes=state.notes, url=url,
                        channel='beta' if self._beta else 'stable', commit=state.commit,
                        status=status, last_checked=state.last_checked, available=available, can_remind=can_remind,
                        can_check=not self._closed and not self._busy and not self._installing and retry_at is None,
                         retry_at=retry_at, beta_unavailable=state.beta_unavailable)

    def begin_install(self, tag: str, worker: Callback, *, restore: bool = False, setup: bool = False) -> bool:
        state = self.snapshot()
        if setup:
            if (restore or self._closed or self._busy or self._installing or '-beta.' in self._installed
                    or tag != 'v' + self._installed):
                return False
        elif restore:
            if self._closed or self._busy or self._installing or '-beta.' not in self._installed:
                return False
        elif (not state['can_check'] or not state['available'] or state['status'] != 'available'
              or tag != state['latest']):
            return False
        self._installing = True
        self._pool.submit(worker)
        self._changed()
        return True

    def finish_install(self, installed_tag: str | None) -> None:
        if installed_tag is not None and self._installing and installed_tag == self._state.tag:
            self._version = order(installed_tag)
            self._installed = installed_tag[1:]
        self._installing = False
        if not self._closed:
            self._changed()

    def view_release(self) -> None:
        if not self._closed and self._state.tag:
            try:
                self._launch(self.snapshot()['url'])
            except (OSError, GLib.Error):
                return

    def skip(self) -> None:
        if not self._closed and not self._installing and self._newer():
            self._commit(replace(self._state, skipped=self._state.tag, remind_at=0))

    def remind_later(self) -> None:
        if self.snapshot()['can_remind']:
            self._commit(replace(self._state, remind_at=int(self._clock()) + DAY))

    def _commit(self, state: State) -> None:
        self._state = state
        state.save(self._beta)
        self._changed()

    def _announce(self) -> None:
        state = self._state
        if not self.snapshot()['available']:
            return
        reminder = bool(state.remind_at)
        if not self._alerts:
            if reminder and self._expired != state.remind_at:
                self._expired = state.remind_at
                self._changed()
            return
        if not reminder and state.notified == state.tag:
            return
        alert = Alert('AI Usage Tracker update available', f'Version {state.tag} is available. Open Settings → Updates.')

        def deliver() -> None:
            try:
                self._notify(alert)
            except OSError:
                return

        self._state = replace(state, notified=state.tag, remind_at=0,
                              reminded=state.tag if reminder else state.reminded)
        self._state.save(self._beta)
        self._pool.submit(deliver)
        self._changed()

    def tick(self) -> None:
        if self._closed:
            return
        now = int(self._clock())
        adjusted = self._state.adjusted(now)
        if adjusted != self._state:
            self._commit(adjusted)
        if self._cooling != (self._retry_at() is not None):
            self._changed()
        if not self._closed:
            self._announce()
        if not self._automatic or self._monotonic() < self._start:
            return
        last = self._state.last_success
        if self._state.retry_at or last is None or now >= last + self._interval:
            self._begin(self._generation)

    def check_now(self) -> None:
        self._begin(None)

    def _begin(self, generation: int | None) -> None:
        if self._closed or self._busy or self._installing or self._retry_at() is not None:
            return
        self._busy = True
        epoch, beta = self._epoch, self._beta

        def worker() -> None:
            from .checker import UpdateError, fetch_latest
            tag, notes, delay, commit = '', '', 0, ''
            beta_unavailable = False
            try:
                result = fetch_latest()
                parse(result.tag)
                if beta:
                    from .beta import latest
                    try:
                        candidate = latest()
                        if order(candidate.tag) > order(result.tag):
                            result = candidate
                            commit = candidate.commit
                    except (OSError, ValueError):
                        beta_unavailable = True
                notes = result.notes.replace('\x00', '').encode()[:65536].decode(errors='ignore')
                tag = result.tag
            except UpdateError as error:
                delay = max(3600, error.retry_after)
            except (OSError, ValueError):
                delay = 3600
            def finish() -> None:
                if epoch != self._epoch:
                    self._busy = False
                    self._changed()
                else:
                    self._complete(generation, tag, notes, delay, commit, beta_unavailable)
            GLib.idle_add(finish)

        self._pool.submit(worker)
        self._changed()

    def _complete(self, generation: int | None, tag: str, notes: str, delay: int, commit: str = '',
                  beta_unavailable: bool = False) -> None:
        if self._closed or not self._busy:
            return
        self._busy = False
        if generation is not None and generation != self._generation and not delay:
            self._changed()
            return
        now = int(self._clock())
        state = self._state.adjusted(now)
        if delay:
            self._retry = self._monotonic() + delay
            self._commit(replace(state, last_checked=now, retry_at=now + delay))
            return
        if (state.tag and not (beta_unavailable and state.commit)
                and (order(tag) < order(state.tag) or (tag == state.tag and commit != state.commit))):
            tag, notes, commit = state.tag, state.notes, state.commit
        self._commit(replace(state, last_checked=now, last_success=now, retry_at=0, beta_unavailable=beta_unavailable,
                             tag=tag, notes=notes, commit=commit, remind_at=state.remind_at if state.tag == tag else 0))
        if not self._closed:
            self._announce()

    def close(self) -> None:
        self._closed = True
        self._listeners.clear()
        self._pool.shutdown(wait=False, cancel_futures=True)
