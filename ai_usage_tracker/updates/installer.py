from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from gi.repository import GLib

from ..ui.updates import InstallState
from ..version import VERSION
from . import verification
from .controller import Callback, Controller
from .helper import Independent
from .guided import eligible
from .recovery import supported
from .transaction_store import opened
from .transaction import Result, Service, Transaction, VerifiedStage
from .transaction_store import Switch


@dataclass(frozen=True, slots=True)
class ManagedInstall:
    """Injected test environment only. A real stop requires an independent helper."""

    root: Path
    service: Service
    source: Callable[[str], verification.ReleaseBundle]

    def run(self, tag: str, progress: Callable[[str], None]) -> Result:
        def prepare() -> VerifiedStage:
            bundle = self.source(tag)
            with closing(bundle.stream):
                release = verification.verify_and_stage(tag, bundle, self.root / 'releases')
            return VerifiedStage(release.tag, release.directory)

        confirmed = Switch('v' + VERSION, tag)
        return Transaction(self.root, self.service, progress).install_bundle(confirmed, prepare)


class InstallerBridge:
    def __init__(self, controller: Controller, managed: ManagedInstall | Independent | None) -> None:
        self.controller = controller
        self.managed = managed
        self._state = InstallState()
        self._listeners: set[Callback] = set()
        self._attempted = ''

    def subscribe(self, callback: Callback) -> Callback:
        self._listeners.add(callback)
        return lambda: self._listeners.discard(callback)

    def snapshot(self) -> InstallState:
        state = self.controller.snapshot()
        offer = self._state
        if isinstance(self.managed, Independent) and not self._state.busy:
            try:
                if '-beta.' in VERSION and state['status'] != 'busy':
                    with opened(self.managed.root) as store:
                        offer = replace(offer, restore=store.retained())
                elif '-beta.' not in VERSION and state['status'] != 'busy' and state['installed'] == VERSION:
                    with opened(self.managed.root) as store:
                        if eligible(store, 'v' + VERSION):
                            offer = replace(offer, setup='v' + VERSION)
                if state.get('commit') and not supported(self.managed.root):
                    hint = 'Set up recovery before installing Beta.' if offer.setup else 'Beta requires managed keyless recovery.'
                    return replace(offer, message=offer.message or hint)
            except (ValueError, OSError):
                return replace(self._state, restore='', message='Check managed recovery files.')
        if (self._state.busy or not state['available'] or not state['can_check']
                or state['status'] != 'available' or state['installed'] != VERSION
                or state['latest'] == self._attempted):
            return offer
        if self.managed is None:
            return replace(self._state, message='This checkout is not a managed installation.')
        trusted = self.managed.trusted() if isinstance(self.managed, Independent) else verification.has_pin()
        if not trusted:
            return replace(self._state, message='No trusted release key is installed.')
        return replace(offer, target=state['latest'])

    def setup(self, tag: str) -> bool:
        managed = self.managed
        if not tag or not isinstance(managed, Independent) or self.snapshot().setup != tag:
            return False

        def worker() -> None:
            result = Result('manual', 'Setup could not start. Reopen the managed launcher and retry.')
            try:
                result = managed.run(tag, lambda event: GLib.idle_add(self._progress, event), setup=True)
            except (ValueError, OSError, RuntimeError):
                result = Result('manual', 'Check the managed Stable files and wait for other updates to finish.')
            finally:
                GLib.idle_add(self._finish, tag, result)

        previous = self._state
        self._state = replace(previous, busy=True, message=f'Verifying Stable {tag} for recovery…')
        if self.controller.begin_install(tag, worker, setup=True):
            return True
        self._state = previous
        return False

    def start(self, tag: str) -> bool:
        """Called only by the exact-version confirmation response on the GTK thread."""
        managed = self.managed
        offer = self.snapshot()
        restore = bool(offer.restore and offer.restore == tag)
        commit = self.controller.snapshot().get('commit', '')
        if managed is None or (not restore and offer.target != tag):
            return False

        def report(event: str) -> None:
            GLib.idle_add(self._progress, event)

        def worker() -> None:
            result = Result('manual', 'Update failed. Check the installation before retrying.')
            try:
                if isinstance(managed, Independent) and (commit or restore):
                    result = managed.run(tag, report, commit=commit, restore=restore)
                else:
                    result = managed.run(tag, report)
            except (verification.VerificationError, ValueError, OSError, RuntimeError):
                result = Result('manual', 'Could not verify or stage the release.')
            finally:
                GLib.idle_add(self._finish, tag, result)

        previous = self._state
        self._state = InstallState(busy=True, message=f'Verifying {tag}…', history=previous.history)
        if not self.controller.begin_install(tag, worker, restore=restore):
            self._state = previous
            return False
        return True

    def _progress(self, event: str) -> None:
        if self._state.busy:
            self._state = replace(self._state, message=f'Updating AI Usage Tracker: {event}…')
            for callback in tuple(self._listeners):
                callback()

    def _finish(self, tag: str, result: Result) -> None:
        self._attempted = tag
        history = (f'{tag}: {result.outcome}', *self._state.history[:9])
        self._state = InstallState(message=result.message, history=history)
        self.controller.finish_install(tag if result.outcome == 'installed' else None)
