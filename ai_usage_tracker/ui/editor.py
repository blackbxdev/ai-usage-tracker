from __future__ import annotations

from collections.abc import Callable, Mapping
from threading import Thread

from gi.repository import GLib, Gtk

from ..config import ConfigError, validate_config
from .fields import FIELDS, ORDERS, PROVIDERS, parse_entry, section, snapshot
from .icon_picker import IconPicker
from .preview import render

type Apply = Callable[[dict], object]
type Probe = Callable[[str, dict, str | None], bool]
type SaveKey = Callable[[str], None]
type Migrate = Callable[[], dict]


def populate(widget: Gtk.Widget, value: object) -> None:
    if isinstance(widget, Gtk.ComboBoxText):
        widget.set_active_id(next((k for k, v in ORDERS.items() if v == value), value[0])
                             if isinstance(value, list) else str(value))
    elif isinstance(widget, Gtk.Switch):
        widget.set_active(value)
    else:
        widget.set_text('' if value is None else str(value))


class EditDialog(Gtk.Dialog):
    def __init__(self, title: str, current: dict, apply: Apply, *, test_provider: Probe | None,
                 save_key: SaveKey | None, migrate: Migrate | None,
                 tests: Mapping[str, Callable[[], bool]] | None = None):
        super().__init__(title=title, modal=True)
        self.current = snapshot(current)
        self.icons: IconPicker | None = None
        self.apply = apply
        self.test_provider = test_provider
        self.save_key = save_key
        self.tests = tests or {}
        self.pending: dict[str, object] = {}
        self.fields: dict[str, Gtk.Widget] = {}
        self.buttons = {}
        self.opt_ins = {}
        self.status = {}
        self.loading = True
        self.key_entry = Gtk.Entry(visibility=False, input_purpose=Gtk.InputPurpose.PASSWORD,
                                   placeholder_text='Keep existing key', no_show_all=True)
        self.key_entry.set_tooltip_text('Save a new OpenRouter API key to the system keyring on Save.')
        self.key_entry.get_accessible().set_name('New OpenRouter API key')
        self.key_entry.connect('changed', self._changed, 'openrouter')
        self.imported = False
        self.migrate_button = Gtk.Button(label='Import Lens settings and usage', no_show_all=True, halign=Gtk.Align.START)
        if migrate is not None:
            self.migrate_button.set_tooltip_text(
                'Load Lens preferences into this draft. Save to import missing daily and key usage history '
                'without overwriting existing data.')
            self.migrate_button.connect('clicked', self._import, migrate)
            self.migrate_button.show()
        self.add_button('_Cancel', Gtk.ResponseType.CANCEL)
        save = self.add_button('_Save', Gtk.ResponseType.OK)
        save.get_style_context().add_class('suggested-action')
        self.error = Gtk.Label(wrap=True, max_width_chars=60, margin=6)
        self.error.get_style_context().add_class('error')
        self.get_content_area().pack_end(self.error, False, False, 0)
        self.connect('response', self._respond)
        self.connect('destroy', self._clear)

    def _clear(self, *_args: object) -> None:
        self.loading = True
        self.pending.clear()
        self.key_entry.set_text('')

    def _import(self, button: Gtk.Button, migrate: Migrate) -> None:
        try:
            draft = snapshot(dict(validate_config(migrate())))
        except Exception:
            self.error.set_text('No compatible Lens settings could be imported.')
            return
        self._clear()
        if 'updates' in self.current:
            draft['updates'] = self.current['updates'].copy()
        for key, check in self.opt_ins.items():
            draft['providers'][key]['enabled'] = check.get_active()
        self.current = draft
        for path, widget in self.fields.items():
            group, key = path.split('.')
            if group == 'updates':
                continue
            populate(widget, section(draft, group)[key])
        self._ready()
        self.imported = True
        button.set_label('Save to import Lens settings and usage')
        button.set_sensitive(False)

    def _transient(self, key: str) -> str | None:
        if (key == 'openrouter' and self.save_key is not None and self.opt_ins[key].get_active()
                and self.fields['openrouter.credential_source'].get_active_id() == 'keyring'):
            return self.key_entry.get_text().strip() or None
        return None

    def _respond(self, dialog: Gtk.Dialog, response: int) -> None:
        if response == Gtk.ResponseType.OK:
            data = self.collect()
            if data is None:
                dialog.stop_emission_by_name('response')
                return
            value = self._transient('openrouter')
            self.key_entry.set_text('')
            if value and self.save_key:
                try:
                    self.save_key(value)
                except Exception:
                    self.error.set_text('Could not save the key. Unlock the keyring and enter the key again.')
                    dialog.stop_emission_by_name('response')
                    return
            try:
                self.apply(data)
            except Exception:
                self.error.set_text(('Key saved. ' if value else '') + 'Could not save settings. Please try again.')
                dialog.stop_emission_by_name('response')
                return
        self.destroy()

    def collect(self, focus: bool = True) -> dict | None:
        data = snapshot(self.current)
        if self.icons is not None:
            data['appearance']['icon_paths'] = self.icons.paths.copy()
        for path, widget in self.fields.items():
            group, key = path.split('.')
            target = section(data, group)
            try:
                if isinstance(widget, Gtk.Switch):
                    target[key] = widget.get_active()
                elif isinstance(widget, Gtk.ComboBoxText):
                    active = widget.get_active_id()
                    if active is None:
                        raise ValueError('Choose an option.')
                    if key in ('interval_hours', 'beta_hours'):
                        target[key] = int(active)
                    else:
                        target[key] = ORDERS[active].copy() if key == 'order' else active
                else:
                    target[key] = parse_entry(key, widget.get_text())
                if key == 'critical_percent' and target[key] >= target['warning_percent']:
                    raise ValueError('Critical must be below warning.')
                if key == 'baseline_gap_seconds' and target[key] <= target['refresh_seconds']:
                    raise ValueError('Use a gap longer than the refresh interval.')
            except ValueError as exc:
                self.error.set_text(f'{FIELDS[group][key].label}: {exc}')
                if focus:
                    if hasattr(self, 'stack'):
                        self.stack.set_visible_child_name('providers' if group in PROVIDERS else group)
                        if group in PROVIDERS:
                            self.tabs.set_current_page(list(PROVIDERS).index(group))
                    widget.grab_focus()
                return None
        self.error.set_text('')
        try:
            return dict(validate_config(data))
        except ConfigError as exc:
            self.error.set_text(str(exc))
            return None

    def _ready(self) -> None:
        if self.icons is not None:
            self.icons.populate(self.current['appearance']['icon_paths'])
        self.loading = False
        for key in PROVIDERS:
            self._changed(None, key)

    def _changed(self, *args: object) -> None:
        if self.loading:
            return
        group = args[-1]
        if isinstance(group, str) and group in self.buttons:
            self.pending.pop(group, None)
            enabled = self.opt_ins[group].get_active()
            available = self.test_provider is not None or group in self.tests
            self.buttons[group].set_sensitive(enabled and available)
            if available:
                self.status[group].set_text('Not tested')
            if group == 'openrouter':
                source = self.fields['openrouter.credential_source'].get_active_id()
                show = enabled and source == 'keyring' and self.save_key is not None
                self.key_entry.set_visible(show)
                self.key_label.set_visible(show)
                if not show and self.key_entry.get_text():
                    self.key_entry.set_text('')
        data = self.collect(focus=False)
        if data is not None:
            self.preview.set_from_pixbuf(render(data, self.high_spend.get_active()))
            metric = data['providers']['codex']['metric']
            self.preview.get_accessible().set_name(f'Sample strip. Codex shows {metric} allowance remaining.')

    def _test(self, button: Gtk.Button, key: str) -> None:
        if not self.opt_ins[key].get_active() or not button.get_sensitive():
            return
        draft = self.collect()
        if draft is None:
            return
        transient = self._transient(key)
        button.set_sensitive(False)
        self.status[key].set_text('Testing…')
        token = self.pending[key] = object()

        def finish(passed: bool) -> None:
            if self.pending.get(key) is token:
                del self.pending[key]
                self.status[key].set_text('Connected' if passed else 'Check sign-in')
                button.set_sensitive(True)

        def run() -> None:
            try:
                if self.test_provider is not None:
                    passed = self.test_provider(key, draft, transient) is True
                else:
                    passed = self.tests[key]() is True
            except Exception:
                passed = False
            GLib.idle_add(finish, passed)

        Thread(target=run, daemon=True).start()
