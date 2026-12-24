from __future__ import annotations

from collections.abc import Callable, Mapping, Set
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from types import ModuleType
from typing import Protocol
from urllib.parse import urlsplit

import gi
from gi.repository import Gtk

from ..config import Config
from ..contracts import Snapshot, StripValue
from ..providers.codex import CodexDisplay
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
        self.menu: Gtk.Menu | None = None

    def publish(self, path: Path, description: str, menu: Gtk.Menu) -> None:
        if self.menu is None:
            self.indicator.set_icon_theme_path(str(path.parent))
        self.indicator.set_icon_full(path.stem, description)
        if self.menu is not menu:
            self.indicator.set_menu(menu)
            self.indicator.set_status(self.status.ACTIVE)
            self.menu = menu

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
        self.rows: dict[tuple[str, str, str, int], Gtk.MenuItem] = {}
        self.published: tuple[bytes, str] | None = None
        self.closed = False

    def _item(self, text: str, callback: Callback | None = None) -> Gtk.MenuItem:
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
        return item

    def _open_updates(self) -> None:
        dialog = self.actions.settings()
        if isinstance(dialog, SettingsDialog):
            dialog.stack.set_visible_child_name('updates')

    def _watch_updates(self, menu: Gtk.Menu, updates: Updates) -> None:
        anchor = menu.get_children()[-1]
        row: Gtk.MenuItem | None = None

        def refresh() -> None:
            nonlocal row
            state = updates.snapshot()
            if not (state['available'] and state['latest']):
                if row is None:
                    return
                row.destroy()
                row = None
                return
            text = f"Update available: {state['latest']}"
            if row is None:
                row = self._item(text, self._open_updates)
                menu.insert(row, menu.get_children().index(anchor) + 1)
                row.show_all()
            elif row.get_label() != text:
                row.set_label(text)

        unsubscribe = updates.subscribe(refresh)
        menu.connect('destroy', lambda _: unsubscribe())
        refresh()

    def _menu(self) -> Gtk.Menu:
        menu = Gtk.Menu()
        if self.actions.analytics is not None:
            menu.append(self._item('Open Analytics', self.actions.analytics))
        menu.append(self._item('Refresh Now', self.actions.refresh))
        if self.actions.updates is not None:
            self._watch_updates(menu, self.actions.updates)
        menu.append(self._item('Open Settings', self.actions.settings))
        menu.append(self._item('Quit', self.actions.quit))
        menu.show_all()
        return menu

    def _sync(self, menu: Gtk.Menu, rows: list[tuple[str, str | None, str]]) -> None:
        # DBusMenu sees insert/remove, not reorder_child. Insert at the final
        # position so new readings never appear below the persistent footer.
        desired = {}
        for provider, text, url in rows:
            if text is not None:
                text = ' '.join(text.replace('\x00', '').split())
                role = 'link' if url else 'line:' + text.partition(':')[0].removeprefix('High ')
            else:
                role = 'separator'
            index = 0
            while (provider, role, url, index) in desired:
                index += 1
            desired[provider, role, url, index] = text
        for key in self.rows.keys() - desired.keys():
            self.rows.pop(key).destroy()
        for position, (key, text) in enumerate(desired.items()):
            item = self.rows.get(key)
            if item is None:
                if text is None:
                    item = Gtk.SeparatorMenuItem()
                else:
                    url = key[2]
                    action = partial(self.actions.open_url, url) if url and self.actions.open_url else None
                    item = self._item(text, action)
                self.rows[key] = item
                menu.insert(item, position)
                item.show_all()
            else:
                if text is not None and item.get_label() != text:
                    item.set_label(text)
                if menu.get_children()[position] is not item:
                    selected = menu.get_selected_item() is item
                    menu.remove(item)
                    menu.insert(item, position)
                    if selected:
                        menu.select_item(item)

    def update(self, views: Mapping[str, Snapshot], config: Config) -> None:
        if self.closed:
            return
        visible = _visible(views, config)
        values = {key: view.strip for key, view in visible.items()}
        if self.menu is None:
            self.menu = self._menu()
        rows: list[tuple[str, str | None, str]] = []
        descriptions = []
        warnings: dict[str, None] = {}
        for key, view in visible.items():
            name = PROVIDERS.get(key, key)
            detail = f'{view.strip.description}: {view.strip.text}'
            show = key == 'codex' and config['providers']['codex']['show_credits']
            if show and isinstance(view, CodexDisplay) and view.balance is not None:
                text = f'{view.strip.text} · {view.balance} cr'
                values[key] = replace(view.strip, text=text)
            descriptions.append(f'{name} {view.strip.description}: {values[key].text}')
            for line in view.menu:
                if shared_warning(line.text):
                    warnings[line.text] = None
            if self.actions.analytics is not None:
                rows.extend((key, text, '') for text in compact_rows(key, view, config))
            else:
                rows.append((key, name, ''))
                lines = [line.text for line in view.menu if line.text != name and line.text not in warnings]
                if key == 'codex' and not show:
                    lines = [s for s in lines if not s.startswith(('Codex credits:', 'Banked reset credits:'))]
                rows.extend((key, text, '') for text in lines or [detail])
                for link in view.links:
                    if self.actions.open_url and link.url in self.approved.get(key, ()):
                        rows.append((key, link.label, link.url))
            rows.append((key, None, ''))
        if not visible:
            descriptions.append('AI Usage Tracker: no providers to display')
            rows.extend([('', descriptions[0], ''), ('', None, '')])
        rows.extend(('', warning, '') for warning in warnings)
        self._sync(self.menu, rows)
        image = self.renderer.render(values, config['appearance'])
        description = '; '.join(descriptions)
        signature = image.tobytes(), description
        if signature != self.published:
            self.backend.publish(self.cache.save(image), description, self.menu)
            self.published = signature

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.backend.close()
        finally:
            if self.menu is not None:
                self.menu.destroy()
                self.rows.clear()
                self.menu = None
            self.cache.close()
