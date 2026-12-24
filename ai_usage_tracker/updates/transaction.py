"""Run from an independent helper, never from the service being stopped."""

import shutil
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from typing import Final, Literal, Protocol, assert_never

from .transaction_store import Busy, Phase, Store, Switch, UnsafeLayout, locked

HEALTH_SECONDS: Final = 30.0
RESERVE_BYTES: Final = 1024 * 1024


@dataclass(frozen=True, slots=True)
class VerifiedStage:
    """Only from the trusted verifier after durable extraction to root/releases/<tag>."""

    tag: str
    directory: Path


@dataclass(frozen=True, slots=True)
class Health:
    tag: str
    responsive: bool


class Service(Protocol):
    """Desktop-user adapter for a launcher bound to root/current. Raise OSError on failure.

    clean must compare the whole tree with trusted metadata for that tag, not run it.
    dependencies checks runtime and desktop prerequisites without modifying the system.
    stop is idempotent. start must enforce timeout in seconds and return fresh UI
    evidence from that process without waiting on providers or migrating user data.
    """

    def clean(self, directory: Path, tag: str) -> bool: ...
    def dependencies(self, directory: Path) -> bool: ...
    def stop(self) -> None: ...
    def start(self, timeout: float) -> Health: ...


@dataclass(frozen=True, slots=True)
class Result:
    outcome: Literal['idle', 'cancelled', 'busy', 'manual', 'installed', 'rolled_back']
    message: str


def _manual(old: str) -> Result:
    return Result('manual', f'Quit AI Usage Tracker. Keep both copies. Verify releases/{old}, restore '
                  f'the current link to releases/{old}, then reopen and check for {old}.')


@dataclass(frozen=True, slots=True)
class Transaction:
    root: Path
    service: Service
    progress: Callable[[str], None] = lambda _: None

    def install(self, stage: VerifiedStage, *, confirmed_tag: str | None) -> Result:
        if not confirmed_tag or confirmed_tag != stage.tag:
            return Result('cancelled', 'Confirm the exact release again to continue.')
        return self._run(stage)

    def recover(self) -> Result:
        """Only restore a pending switch; never resume installation or repeat a restart."""
        return self._run(None)

    def install_bundle(self, confirmed: Switch, prepare: Callable[[], VerifiedStage]) -> Result:
        """Keep the same exclusive lock from layout checks through verification and restart."""
        return self._run(None, confirmed, prepare)

    def _run(self, stage: VerifiedStage | None, confirmed: Switch | None = None,
             prepare: Callable[[], VerifiedStage] | None = None) -> Result:
        try:
            with locked(self.root) as store:
                last = store.latest()
                if last is not None:
                    match last.phase:
                        case Phase.PENDING:
                            if stage is None and confirmed is None:
                                return self._rollback(store, last.switch)
                            return Result('manual', 'Recover the interrupted update before installing.')
                        case Phase.RESTORING | Phase.FAILED:
                            return _manual(last.switch.old)
                        case Phase.INSTALLED | Phase.ROLLED_BACK:
                            pass
                        case unknown:
                            assert_never(unknown)
                if confirmed is not None and prepare is not None:
                    if store.current != confirmed.old:
                        raise UnsafeLayout
                    if confirmed.restore:
                        if confirmed.new != store.retained():
                            raise UnsafeLayout
                    else:
                        self._check(store, confirmed.old)
                    stage = prepare()
                    if stage.tag != confirmed.new or store.current != confirmed.old:
                        raise UnsafeLayout
                if stage is None:
                    return Result('idle', 'No pending switch.')
                self._report('preflight')
                change = confirmed or Switch(store.current, stage.tag)
                if stage.directory != self.root / 'releases' / change.new:
                    raise UnsafeLayout
                if change.restore:
                    if change.new != store.retained():
                        raise UnsafeLayout
                else:
                    self._check(store, change.old)
                self._check(store, change.new)
                if shutil.disk_usage(self.root).free < RESERVE_BYTES:
                    return Result('manual', 'Free disk space before updating. See docs/UPDATES.md.')
                if self.service.dependencies(stage.directory) is not True:
                    return Result('manual', 'Check the desktop and runtime prerequisites in README.md.')
                if store.current != change.old:
                    raise UnsafeLayout
                if change.restore:
                    from .. import config
                    change = replace(change, prior_beta=config.load_config()['updates']['channel'] == 'beta')
                store.begin(change)
                return self._switch(store, change)
        except Busy:
            return Result('busy', 'Another update is in progress.')
        except (OSError, ValueError, RuntimeError):
            return Result('manual', 'Check the installation and use the manual steps in docs/UPDATES.md.')

    def _report(self, event: str) -> None:
        with suppress(OSError, ValueError, RuntimeError):
            self.progress(event)

    def _check(self, store: Store, tag: str) -> None:
        if self.service.clean(store.release(tag), tag) is not True:
            raise UnsafeLayout

    def _start(self, expected: str) -> None:
        deadline = monotonic() + HEALTH_SECONDS
        health = self.service.start(HEALTH_SECONDS)
        if (monotonic() > deadline or not isinstance(health, Health)
                or health.tag != expected or health.responsive is not True):
            raise TimeoutError

    def _switch(self, store: Store, change: Switch) -> Result:
        try:
            self._report('stop')
            self.service.stop()
            self._report('switch')
            self._check(store, change.new)
            store.select(change.old, change.new)
            change.sync_channel(rollback=False)
            self._report('restart')
            self._start(change.new)
        except (OSError, ValueError, RuntimeError):
            return self._rollback(store, change)
        try:
            store.record(change, Phase.INSTALLED)
        except (OSError, ValueError, RuntimeError):
            last = store.latest()
            if last and last.switch == change and last.phase == Phase.INSTALLED:
                return Result('manual', f'AI Usage Tracker {change.new} is running. Could not confirm '
                              'the update history was saved. Check it before updating again.')
            return self._rollback(store, change)
        with suppress(OSError):
            store.disarm()
        return Result('installed', f'AI Usage Tracker {change.new} is running.')

    def _rollback(self, store: Store, change: Switch) -> Result:
        try:
            self._report('rollback')
            self._check(store, change.old)
            selected = store.current
            if selected not in (change.old, change.new):
                raise UnsafeLayout
            self.service.stop()
            if selected == change.new:
                store.select(change.new, change.old)
            elif store.current != change.old:
                raise UnsafeLayout
            change.sync_channel(rollback=True)
            store.disarm()
            with suppress(OSError, ValueError, RuntimeError):
                store.record(change, Phase.RESTORING)
            self._start(change.old)
        except (OSError, ValueError, RuntimeError):
            with suppress(OSError, ValueError, RuntimeError):
                store.record(change, Phase.FAILED)
            return _manual(change.old)
        try:
            store.record(change, Phase.ROLLED_BACK)
        except (OSError, ValueError, RuntimeError):
            return Result('manual', f'AI Usage Tracker {change.old} is running. Check the update history '
                          'manually before trying another update.')
        return Result('rolled_back', f'Update interrupted. Restored AI Usage Tracker {change.old}.')
