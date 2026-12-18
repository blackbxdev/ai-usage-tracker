"""Owner-loop polling with an injected worker dispatcher."""

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from time import monotonic

from .contracts import MenuLine, Provider, Settings, Snapshot, StripValue
from .registry import Registry

type Work = Callable[[], Snapshot | None]
type Complete = Callable[[Snapshot | None], bool]
type Dispatch = Callable[[Work, Complete], None]


def _section(config: Settings, key: str) -> Settings:
    section = config.get(key, {})
    if not isinstance(section, dict):
        raise ValueError('Expected a configuration object')
    return section


def _positive(value: object) -> int:
    if type(value) is not int or value < 1:
        raise ValueError('Expected a positive integer')
    return value


@dataclass(slots=True, eq=False)
class _Slot:
    provider: Provider
    settings: Settings
    interval: int
    due: float
    pending: object | None = None
    latest: Snapshot | None = None
    failures: int = 0

    def view(self, threshold: int) -> Snapshot:
        current = self.latest or Snapshot(self.provider.placeholder)
        if not self.failures:
            return current
        strip = current.strip if self.failures < threshold else StripValue('!', 'Unavailable')
        return Snapshot(strip, (MenuLine('Refresh failed'),), current.links)


class Scheduler:
    def __init__(self, registry: Registry, dispatch: Dispatch, *, clock: Callable[[], float] = monotonic,
                 accept: Callable[[Snapshot], Snapshot] | None = None,
                 on_failure: Callable[[str], None] | None = None) -> None:
        self._accept = accept
        self._on_failure = on_failure
        self._registry = registry
        self._dispatch = dispatch
        self._clock = clock
        self._slots: dict[str, _Slot] = {}
        self._threshold = 3

    def configure(self, config: Settings) -> None:
        """Apply validated v1 config atomically, retaining unaffected polling state."""
        providers = _section(config, 'providers')
        threshold = _positive(_section(config, 'advanced').get('stale_after_failures', 3))
        order = _section(config, 'appearance').get('order', [])
        if not isinstance(order, list) or not all(isinstance(key, str) for key in order):
            raise ValueError('Expected an ordered list of provider IDs')

        slots: dict[str, _Slot] = {}
        now = self._clock()
        for provider in self._registry.ordered(order):
            key = provider.provider_id
            settings = _section(providers, key)
            if settings.get('enabled') is not True:
                continue
            interval = _positive(settings.get('refresh_seconds'))
            slot = self._slots.get(key)
            if slot is None or slot.settings != settings:
                slot = _Slot(provider, deepcopy(settings), interval, now)
            slots[key] = slot
        self._slots = slots
        self._threshold = threshold

    def views(self, *, show_disconnected: bool = True) -> dict[str, Snapshot]:
        return {key: slot.view(self._threshold) for key, slot in self._slots.items()
                if show_disconnected or (slot.latest is not None and slot.failures < self._threshold)}

    def reformat(self, key: str, render: Callable[[Snapshot], Snapshot]) -> None:
        slot = self._slots.get(key)
        if slot is not None and slot.latest is not None:
            slot.latest = render(slot.latest)

    def tick(self, *, force: bool = False) -> None:
        now = self._clock()
        for slot in self._slots.values():
            if slot.pending is None and (force or now >= slot.due):
                slot.due = now + slot.interval
                self._start(slot)

    def _start(self, slot: _Slot) -> None:
        ticket = object()
        slot.pending = ticket
        key = slot.provider.provider_id

        def work() -> Snapshot | None:
            # Skip queued work invalidated before the worker started.
            if self._slots.get(key) is not slot or slot.pending is not ticket:
                return None
            try:
                return slot.provider.poll(deepcopy(slot.settings))
            except Exception:
                # Adapter exceptions can contain private response data.
                return None

        def complete(result: Snapshot | None) -> bool:
            if self._slots.get(key) is not slot or slot.pending is not ticket:
                return False
            slot.pending = None
            if result is None:
                slot.failures += 1
                if self._on_failure is not None:
                    self._on_failure(key)
            else:
                slot.latest = self._accept(result) if self._accept else result
                slot.failures = 0
            return True

        try:
            self._dispatch(work, complete)
        except Exception:
            # A rejected submission must not leave a provider permanently busy.
            complete(None)
