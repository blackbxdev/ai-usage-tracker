"""Windows tray controller; QApplication owns dispatch and shutdown."""
import re
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Final, Protocol

from ..config import Config
from ..contracts import LinkAction, Snapshot
from ..notifications import Alert
from ..portable import Services, ServiceUnavailable
from . import services

NAMES: Final = {'openrouter': 'OpenRouter', 'codex': 'Codex', 'claude': 'Claude'}


@dataclass(frozen=True, slots=True)
class Group:
    key: str
    title: str
    lines: tuple[str, ...]
    links: tuple[LinkAction, ...]
    level: int
    label: str
    path: str | None
    show_icons: bool


def group(key: str, view: Snapshot, config: Config) -> Group:
    appearance = config['appearance']
    prefs = config['providers'][key]
    text = view.strip.text
    metric = prefs.get('metric', 'balance')
    level = int(view.strip.highlight and appearance['highlight_burn'])
    label = '–'
    if text == '!':
        label, level, metric = '!', 2, 'Unavailable'
    elif match := re.match(r'\$?(-?\d+(?:\.\d+)?)', text):
        value = float(match[1])
        label = f'{value:.0f}' if abs(value) < 999.5 else ('1k+' if value > 0 else '−1k')
        if 'warning_percent' in prefs:
            level = int(value <= prefs['warning_percent']) + int(value <= prefs.get('critical_percent', -1))
    else:
        metric = view.strip.description
    title = f'{NAMES[key]} {metric}: {text}'
    return Group(key, title, tuple(row.text for row in view.menu), view.links, level, label,
                 appearance['icon_paths'].get(key), appearance['show_icons'])


@dataclass(frozen=True, slots=True)
class Badge:
    primary: Group | None
    tip: str


class Icon(Protocol):
    def update(self, badge: Badge) -> None: ...
    def notify(self, alert: Alert) -> None: ...
    def close(self) -> None: ...


class Backend(Protocol):
    def create(self) -> Icon: ...
    def menu(self, groups: tuple[Group, ...]) -> None: ...
    def close(self) -> None: ...


class Shell:
    def __init__(self, backend: Backend) -> None:
        self.backend = backend
        self.icons: dict[str, Icon] = {}
        self._badges: dict[str, Badge] = {}
        self.closed = False
        self.services = Services(load_key=services.load_key, save_key=services.save_key,
                                 set_login=services.set_login, change_login=services.change_login,
                                 notify=self.notify, open_url=services.open_url)

    def notify(self, alert: Alert) -> None:
        if not self.icons:
            raise ServiceUnavailable('Tray unavailable')
        next(iter(self.icons.values())).notify(alert)

    def render(self, views: Mapping[str, Snapshot], config: Config, mode: str) -> None:
        if self.closed:
            return
        groups = tuple(group(k, views[k], config) for k in config['appearance']['order']
                       if k in views and config['providers'][k]['enabled'])
        if mode == 'providers' and groups:
            badges = {g.key: Badge(g, g.title) for g in groups}
        else:
            primary = max(groups, key=lambda g: g.level, default=None)
            tip = '\n'.join(g.title for g in groups) or 'AI Usage Tracker — No visible readings'
            badges = {'single': Badge(primary, tip)}
        updated = {}
        with ExitStack() as rollback:
            for key, badge in badges.items():
                icon = self.icons.get(key)
                if icon is None:
                    icon = self.backend.create()
                    rollback.callback(icon.close)
                else:
                    # A native update can fail after changing the image but before the tooltip.
                    rollback.callback(icon.update, self._badges[key])
                icon.update(badge)
                updated[key] = icon
            self.backend.menu(groups)
            rollback.pop_all()
        previous, self.icons = self.icons, updated
        self._badges = badges
        with ExitStack() as retired:
            for key in previous.keys() - updated.keys():
                retired.callback(previous[key].close)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        with ExitStack() as cleanup:
            cleanup.callback(self.backend.close)
            for icon in self.icons.values():
                cleanup.callback(icon.close)
            self.icons.clear()
            self._badges.clear()


def create_shell(*, refresh: Callable[[], None], settings: Callable[[], None],
                 quit: Callable[[], None], open_url: Callable[[str], None]) -> Shell:
    from .tray import Tray
    return Shell(Tray((('Refresh Now', refresh), ('Open Settings', settings), ('Quit', quit)), open_url))
