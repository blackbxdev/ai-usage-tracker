from __future__ import annotations

from collections.abc import Callable, Mapping, Set
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import ModuleType
from typing import Protocol
from urllib.parse import urlsplit

import gi
from gi.repository import Gtk

from ..config import Config
from ..contracts import Snapshot, StripValue
from .compact_menu import compact_rows, shared_warning
from .dialogs import SettingsDialog
from .fields import PROVIDERS
from .strip import IconCache, StripRenderer
from .updates import Updates

type Callback = Callable[[], object]


@dataclass(frozen=True, slots=True)
class Actions:
    refresh: Callback
    settings: Callback
    quit: Callback
    open_url: Callable[[str], object] | None = None
    updates: Updates | None = None
    analytics: Callback | None = None


class Backend(Protocol):
    def publish(self, path: Path, description: str, menu: Gtk.Menu) -> None: ...
    def close(self) -> None: ...


class AyatanaBackend:
    def __init__(self, panel: ModuleType | None = None) -> None:
        if panel is None:
            gi.require_version('AyatanaAppIndicator3', '0.1')
            from gi.repository import AyatanaAppIndicator3 as App
        else:
            App = panel

        self.status = App.IndicatorStatus
        self.indicator = App.Indicator.new('ai-usage-tracker', 'ai-usage-tracker', App.IndicatorCategory.APPLICATION_STATUS)
        self.indicator.set_title('AI Usage Tracker')
        self.indicator.set_label('', '')

    def publish(self, path: Path, description: str, menu: Gtk.Menu) -> None:
        self.indicator.set_icon_theme_path(str(path.parent))
        self.indicator.set_icon_full(path.stem, description)
        self.indicator.set_menu(menu)
        self.indicator.set_status(self.status.ACTIVE)

    def close(self) -> None:
        self.indicator.set_status(self.status.PASSIVE)


def _https(url: str) -> bool:
    if not url.isprintable() or ' ' in url or '\\' in url:
        return False
    try:
        parts = urlsplit(url)
        return (parts.scheme == 'https' and bool(parts.hostname) and parts.username is None
                and parts.port in (None, 443))
    except ValueError:
        return False


def _visible(views: Mapping[str, Snapshot], config: Config) -> dict[str, Snapshot]:
    providers: Mapping[str, object] = config['providers']
    order = dict.fromkeys([*config['appearance']['order'], *views, *providers])
    result = {}
    for key in order:
        settings = providers.get(key)
        if not isinstance(settings, dict) or settings.get('enabled') is not True:
            continue
        if key in views:
            result[key] = views[key]
        elif config['general']['show_disconnected']:
            if key in ('codex', 'claude'):
                value = StripValue('--%', f"{settings.get('metric', 'weekly')} remaining")
            elif key == 'openrouter':
                value = StripValue('$--.--', 'Balance unavailable')
            else:
                value = StripValue('--', 'Unavailable')
            result[key] = Snapshot(value)
    return result


class Indicator:
    def __init__(self, actions: Actions, *, backend: Backend | None = None,
                 renderer: StripRenderer | None = None,
                 approved_urls: Mapping[str, Set[str]] | None = None) -> None:
        self.actions = actions
        self.backend = backend if backend is not None else AyatanaBackend()
        self.renderer = renderer if renderer is not None else StripRenderer()
        self.approved = {key: frozenset(url for url in urls if _https(url))
                         for key, urls in (approved_urls or {}).items()}
        self.cache = IconCache()
        self.menu: Gtk.Menu | None = None
        self.closed = False

    def _item(self, menu: Gtk.Menu, text: str, callback: Callback | None = None) -> Gtk.MenuItem:
        item = Gtk.MenuItem(label=' '.join(text.replace('\x00', '').split()), use_underline=False)
        if callback is None:
            item.set_sensitive(False)
        else:
            def activate(widget: Gtk.MenuItem) -> None:
                if self.closed or widget.get_parent() is not self.menu:
                    return
                try:
                    callback()
                except Exception:
                    if not self.closed and widget.get_parent() is self.menu:
                        widget.set_label('Action failed — try again')

            item.connect('activate', activate)
        menu.append(item)
        return item

    def _open_updates(self) -> None:
        dialog = self.actions.settings()
        if isinstance(dialog, SettingsDialog):
            dialog.stack.set_visible_child_name('updates')

    def _watch_updates(self, menu: Gtk.Menu, updates: Updates) -> None:
        position = len(menu.get_children())
        row: Gtk.MenuItem | None = None

        def refresh() -> None:
            nonlocal row
            state = updates.snapshot()
            if row is not None:
                row.destroy()
                row = None
            if state['available'] and state['latest']:
                item = self._item(menu, f"Update available: {state['latest']}", self._open_updates)
                menu.reorder_child(item, position)
                item.show_all()
                row = item

        unsubscribe = updates.subscribe(refresh)
        menu.connect('destroy', lambda _: unsubscribe())
        refresh()

    def update(self, views: Mapping[str, Snapshot], config: Config) -> None:
        if self.closed:
            return
        visible = _visible(views, config)
        values = {key: view.strip for key, view in visible.items()}
        path = self.cache.save(self.renderer.render(values, config['appearance']))
        menu = Gtk.Menu()
        descriptions = []
        warnings: dict[str, None] = {}
        for key, view in visible.items():
            name = PROVIDERS.get(key, key)
            detail = f'{view.strip.description}: {view.strip.text}'
            descriptions.append(f'{name} {detail}')
            for line in view.menu:
                if shared_warning(line.text):
                    warnings[line.text] = None
            if self.actions.analytics is not None:
                for text in compact_rows(key, view, config):
                    self._item(menu, text)
            else:
                self._item(menu, name)
                lines = [line.text for line in view.menu if line.text != name and line.text not in warnings]
                for text in lines or [detail]:
                    self._item(menu, text)
                for link in view.links:
                    if self.actions.open_url and link.url in self.approved.get(key, ()):
                        self._item(menu, link.label, partial(self.actions.open_url, link.url))
            menu.append(Gtk.SeparatorMenuItem())
        if not visible:
            descriptions.append('AI Usage Tracker: no providers to display')
            self._item(menu, descriptions[0])
            menu.append(Gtk.SeparatorMenuItem())
        for warning in warnings:
            self._item(menu, warning)
        if self.actions.analytics is not None:
            self._item(menu, 'Open Analytics', self.actions.analytics)
        self._item(menu, 'Refresh Now', self.actions.refresh)
        if self.actions.updates is not None:
            self._watch_updates(menu, self.actions.updates)
        self._item(menu, 'Open Settings', self.actions.settings)
        self._item(menu, 'Quit', self.actions.quit)
        menu.show_all()
        self.backend.publish(path, '; '.join(descriptions), menu)
        previous, self.menu = self.menu, menu
        if previous is not None:
            previous.destroy()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.backend.close()
        finally:
            if self.menu is not None:
                self.menu.destroy()
                self.menu = None
            self.cache.close()
