"""Qt owns scheduling, settings and application lifetime."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from typing import Final, Protocol

from ..config import Appearance, Config
from ..contracts import Snapshot, StripValue
from ..portable import Services
from ..providers.openrouter import ACTIVITY, DASHBOARD
from .services import desktop_services

NAMES: Final = {'openrouter': 'OpenRouter', 'codex': 'Codex', 'claude': 'Claude'}
Callback = Callable[[], None]


@dataclass(frozen=True, slots=True)
class Actions:
    refresh: Callback
    settings: Callback
    quit: Callback
    open_url: Callable[[str], None]


@dataclass(frozen=True, slots=True)
class Row:
    title: str = ''
    key: str = ''
    action: Callback | None = field(default=None, compare=False)
    provider: str = ''


@dataclass(frozen=True, slots=True)
class Reading:
    provider: str
    value: StripValue


@dataclass(frozen=True, slots=True)
class Frame:
    strip: tuple[Reading, ...]
    rows: tuple[Row, ...]
    tooltip: str
    appearance: Appearance


class Bar(Protocol):
    def show(self, frame: Frame) -> None: ...
    def close(self) -> None: ...


class Shell:
    def __init__(self, bar: Bar, services: Services, actions: Actions) -> None:
        self.bar = bar
        self.services = services
        self.actions = actions
        self.closed = False

    def render(self, views: Mapping[str, Snapshot], config: Config, mode: str) -> None:
        if self.closed:
            return
        appearance = config['appearance']
        readings = []
        rows = []
        tooltip = []
        for key in appearance['order']:
            if key not in views or key not in NAMES:
                continue
            view = views[key]
            readings.append(Reading(key, view.strip))
            title = f'{NAMES[key]}   {view.strip.text}'
            tooltip.append(f'{title} — {view.strip.description}')
            rows.append(Row(title, provider=key))
            rows.extend(Row(line.text) for line in view.menu)
            if not view.menu:
                rows.append(Row(view.strip.description))
            for link in view.links:
                if key == 'openrouter' and link in (DASHBOARD, ACTIVITY):
                    shortcut = 'd' if link == DASHBOARD else 'a'
                    rows.append(Row(link.label, shortcut, partial(self.actions.open_url, link.url)))
            rows.append(Row())
        if not readings:
            rows.extend((Row('No readings available'), Row()))
        rows.extend((Row('Refresh Now', 'r', self.actions.refresh),
                     Row('Settings…', ',', self.actions.settings), Row(),
                     Row('Quit AI Usage Tracker', 'q', self.actions.quit)))
        strip = readings[:1] if mode == 'compact' else readings
        self.bar.show(Frame(tuple(strip), tuple(rows), '\n'.join(tooltip) or 'AI Usage Tracker', appearance))

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.bar.close()


def create_shell(*, refresh: Callback, settings: Callback, quit: Callback,
                 open_url: Callable[[str], None]) -> Shell:
    from .appkit import StatusBar

    services = desktop_services()
    return Shell(StatusBar(), services, Actions(refresh, settings, quit, open_url))
