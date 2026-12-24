from __future__ import annotations

from collections.abc import Callable, Mapping
from zoneinfo import available_timezones

from gi.repository import Gtk

from ..config import validate_config
from ..readings import LocalTime
from .editor import Apply, EditDialog, Migrate, Probe, SaveKey, populate
from .fields import FIELDS, ORDERS, PROVIDERS, Field, section
from .claude import Connection, Monitor
from .icon_picker import IconPicker
from .settings_layout import Groups, PAGES, sidebar, style
from .updates import Installer, Updates, UpdatesPage


def timezone_picker() -> Gtk.ComboBoxText:
    combo = Gtk.ComboBoxText.new_with_entry()
    combo.append_text('system')
    for zone in sorted(available_timezones()):
        combo.append_text(zone)

    def matches(completion: Gtk.EntryCompletion, query: str, row: Gtk.TreeIter) -> bool:
        zone = completion.get_model().get_value(row, 0)
        return query.strip().casefold().replace(' ', '_') in zone.casefold()

    completion = Gtk.EntryCompletion()
    completion.set_model(combo.get_model())
    completion.set_text_column(0)
    completion.set_match_func(matches)
    entry = combo.get_child()
    entry.set_completion(completion)
    entry.set_placeholder_text('Search by city')
    entry.set_max_length(128)
    entry.set_width_chars(17)
    return combo


def control(field: Field, value: object) -> Gtk.Widget:
    if field.choices:
        widget = Gtk.ComboBoxText()
        for choice in field.choices:
            if choice in ORDERS:
                widget.append(choice, ' → '.join(PROVIDERS[k] for k in ORDERS[choice]))
                continue
            widget.append(choice, PROVIDERS.get(choice, 'Codex CLI' if choice == 'cli' else choice.capitalize()))
    elif isinstance(field.default, bool):
        widget = Gtk.Switch(halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
    else:
        widget = Gtk.Entry(max_length=128)
    populate(widget, value)
    widget.set_tooltip_text(field.help)
    widget.get_accessible().set_name(field.label)
    return widget


class Form(EditDialog):
    def bind_claude(self, monitor: Monitor) -> None:
        switch = self.opt_ins['claude']
        grid = switch.get_parent()
        switch.set_no_show_all(True)
        switch.hide()
        self.connection = Connection(switch, monitor)
        grid.attach(self.connection, 1, 0, 1, 1)
        grid.insert_row(1)
        grid.attach(self.connection.status, 0, 1, 2, 1)

    def _group(self, group: str, *, compact: bool = False) -> Gtk.Widget:
        groups = None if compact else Groups(group)
        grid = Gtk.Grid(column_spacing=14, row_spacing=8)
        title = PROVIDERS.get(group, group.capitalize())
        heading = Gtk.Label(label=f'<b>{title}</b>', use_markup=True, xalign=0, hexpand=True)
        grid.attach(heading, 0, 0, 1, 1)
        row = 1
        for key, field in FIELDS[group].items():
            if compact and key not in ('enabled', 'workspace_id', 'credential_source', 'metric'):
                continue
            value = section(self.current, group)[key]
            if key == 'timezone':
                container = timezone_picker()
                widget = container.get_child()
                populate(widget, value)
                widget.set_tooltip_text(field.help)
                widget.get_accessible().set_name(field.label)
            else:
                container = widget = control(field, value)
            self.fields[f'{group}.{key}'] = widget
            widget.connect('notify::active' if isinstance(widget, Gtk.Switch) else 'changed', self._changed, group)
            if key == 'enabled' and group in PROVIDERS:
                self.opt_ins[group] = widget
                widget.get_accessible().set_name(f'Monitor {title}')
                if compact:
                    grid.attach(widget, 1, 0, 1, 1)
                    continue
            if groups is not None:
                if isinstance(container, Gtk.Entry) and key != 'workspace_id':
                    widget.set_width_chars(8)
                    widget.set_alignment(1)
                grid = groups.field(key, field, container)
                row = 1
            else:
                widget.set_size_request(180, -1)
                label = Gtk.Label(label=field.label, xalign=0, hexpand=True, tooltip_text=field.help)
                label.set_mnemonic_widget(widget)
                grid.attach(label, 0, row, 1, 1)
                grid.attach(container, 1, row, 1, 1)
                info = Gtk.Image.new_from_icon_name('dialog-information-symbolic', Gtk.IconSize.MENU)
                info.set_tooltip_text(field.help)
                grid.attach(info, 2, row, 1, 1)
                row += 1
            if key == 'credential_source' and group == 'openrouter':
                self.key_label = Gtk.Label(label='New key for keyring', xalign=0, no_show_all=True)
                grid.attach(self.key_label, 0, row, 1, 1)
                grid.attach(self.key_entry, 1, row, 1, 1)
                row += 1
            if group != 'claude' and key in ('workspace_id', 'metric'):
                button = self.buttons[group] = Gtk.Button(label='Test connection')
                button.set_tooltip_text(f'Contact {title} once with these settings, without saving.')
                button.connect('clicked', self._test, group)
                if groups is not None:
                    grid = groups.row()
                    row = 0
                    button.set_valign(Gtk.Align.CENTER)
                self.status[group] = Gtk.Label(label='Test unavailable', xalign=0, hexpand=True)
                grid.attach(self.status[group], 0, row, 1, 1)
                grid.attach(button, 1, row, 1, 1)
                row += 1
        return groups if groups is not None else grid

    def _preview(self, parent: Gtk.Box) -> None:
        row = Gtk.Box(spacing=16, margin=12, halign=Gtk.Align.CENTER)
        row.add(Gtk.Label(label='Sample strip'))
        self.preview = Gtk.Image()
        css = Gtk.CssProvider()
        css.load_from_data(b'image { background: #202124; padding: 8px 14px; border-radius: 6px; }')
        self.preview.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        row.add(self.preview)
        self.high_spend = Gtk.CheckButton(label='Simulate high spend')
        self.high_spend.connect('toggled', self._changed, 'preview')
        row.add(self.high_spend)
        parent.pack_start(row, False, False, 0)
        self._ready()


def about_link(label: str, uri: str, context: str) -> Gtk.LinkButton:
    button = Gtk.LinkButton.new_with_label(uri, label)
    button.set_halign(Gtk.Align.START)
    button.get_accessible().set_name(f'{context}: {label}')
    return button


def populate_about(box: Gtk.Box) -> None:
    from pathlib import Path
    from ..version import VERSION
    if '-beta.' in VERSION:
        sha = (Path(__file__).parents[1] / 'build.sha').read_text('ascii')
        box.add(Gtk.Label(label=f'Beta {VERSION}\n{sha}', selectable=True, xalign=0))
        box.add(about_link('Report a beta issue', 'https://github.com/blackbxdev/ai-usage-tracker/issues/new',
                           'Do not include credentials or personal data.'))
    box.add(Gtk.Label(label='<big><b>AI Usage Tracker</b></big>', use_markup=True, xalign=0))
    box.add(Gtk.Label(label='Track spending and remaining allowance in your desktop panel.\n'
                            'The preview uses sample values only.', wrap=True, xalign=0))
    links = Gtk.Grid(column_spacing=16, row_spacing=4)
    repo = about_link('blackbxdev/ai-usage-tracker', 'https://github.com/blackbxdev/ai-usage-tracker', 'GitHub repository')
    author = about_link('@blackbxdev', 'https://x.com/blackbxdev', 'Author on X')
    author.set_image(Gtk.Image.new_from_icon_name('external-link-symbolic', Gtk.IconSize.MENU))
    author.set_always_show_image(True)
    for row, (name, button) in enumerate((('Repository', repo), ('Author', author))):
        links.attach(Gtk.Label(label=name, xalign=0), 0, row, 1, 1)
        links.attach(button, 1, row, 1, 1)
    box.add(links)
    box.add(Gtk.Separator())
    terms = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    terms.add(Gtk.Label(label='<b>License</b>', use_markup=True, xalign=0))
    terms.add(about_link('PolyForm Shield 1.0.0', 'https://polyformproject.org/licenses/shield/1.0.0', 'License'))
    terms.add(Gtk.Label(label='Personal and internal business use are allowed.', wrap=True, xalign=0))
    terms.add(Gtk.Label(label='Using AI Usage Tracker to provide a competing product or service requires separate '
                              'permission, even if you offer it for free. See the license for exceptions.',
                        wrap=True, xalign=0))
    box.add(terms)


class SettingsDialog(Form):
    def __init__(self, current: dict, apply: Apply, *, test_provider: Probe | None = None,
                 save_key: SaveKey | None = None, migrate: Migrate | None = None,
                 updates: Updates | None = None, installer: Installer | None = None):
        if updates is not None and 'updates' not in current:
            current = {**current, 'updates': {}}
        super().__init__('AI Usage Tracker Settings', current, apply, test_provider=test_provider,
                         save_key=save_key, migrate=migrate)
        style(self)
        work = self.get_display().get_primary_monitor() or self.get_display().get_monitor(0)
        area = work.get_workarea()
        self.set_default_size(min(980, area.width - 32), min(790, area.height - 80))
        actions = self.get_widget_for_response(Gtk.ResponseType.OK).get_parent()
        actions.set_margin_end(16)
        actions.set_margin_bottom(16)
        self.stack = Gtk.Stack(hexpand=True, vexpand=True)
        body = Gtk.Box()
        pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        title = Gtk.Label(name='page-title', xalign=0, margin_start=24, margin_top=22)
        pane.add(title)
        pane.add(self.stack)
        self.get_content_area().pack_start(body, True, True, 0)
        for page in PAGES:
            if page == 'updates' and updates is None:
                continue
            if page == 'providers':
                self.tabs = Gtk.Notebook()
                self.stack.add_titled(self.tabs, page, 'Providers')
                for key, name in PROVIDERS.items():
                    scroll = Gtk.ScrolledWindow()
                    grid = self._group(key)
                    grid.set_border_width(24)
                    scroll.add(grid)
                    self.tabs.append_page(scroll, Gtk.Label(label=name))
                continue
            scroll = Gtk.ScrolledWindow()
            self.stack.add_titled(scroll, page, page.capitalize())
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20, margin=24, margin_top=10)
            scroll.add(box)
            if page == 'about':
                populate_about(box)
                continue
            if page == 'updates' and updates is not None:
                clock = LocalTime(validate_config({'version': 1, 'general': self.current['general']}))
                box.set_spacing(12)
                self.updates_page = UpdatesPage(updates, clock, installer)
                box.add(self.updates_page)
            box.add(self._group(page))
            if page == 'updates':
                channel = self.fields['updates.channel']
                warning = Gtk.Label(xalign=0, wrap=True, no_show_all=True,
                                    label='Beta builds may crash. Save to opt in. Only managed keyless installs can update.')
                box.add(warning)
                channel.connect('changed', lambda widget: warning.set_visible(widget.get_active_id() == 'beta'))
                warning.set_visible(channel.get_active_id() == 'beta')
            if page == 'general':
                box.add(self.migrate_button)
            if page == 'appearance':
                self.icons = IconPicker(lambda: self._changed(None, 'appearance'))
                box.add(self.icons)
        rail, self.navigation = sidebar(self.stack, title)
        body.add(rail)
        body.add(pane)
        sample = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.NEVER)
        pane.pack_start(sample, False, False, 0)
        sample_box = Gtk.Box()
        sample.add(sample_box)
        self._preview(sample_box)
        for child in (self.error, actions.get_parent()):
            self.get_content_area().remove(child)
            pane.pack_start(child, False, False, 0)
        row = self.preview.get_parent()
        row.set_spacing(8)
        row.set_hexpand(True)
        row.show_all()
        row.set_no_show_all(True)
        self.stack.connect('notify::visible-child-name', lambda stack, _: row.set_visible(
            stack.get_visible_child_name() not in ('updates', 'about')))


class OnboardingDialog(Form):
    def __init__(self, current: dict, apply: Apply, tests: Mapping[str, Callable[[], bool]] | None = None,
                 *, test_provider: Probe | None = None, save_key: SaveKey | None = None,
                 migrate: Migrate | None = None):
        super().__init__('Welcome to AI Usage Tracker', current, apply, tests=tests, test_provider=test_provider,
                         save_key=save_key, migrate=migrate)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin=20, spacing=12)
        self.get_content_area().pack_start(box, True, True, 0)
        box.add(Gtk.Label(label='<big><b>Choose what to monitor</b></big>', use_markup=True, xalign=0))
        box.add(Gtk.Label(label='Test a connection once, or save to start regular checks.\n'
                                'Leave all off to set up later.', xalign=0))
        for key in PROVIDERS:
            section(self.current, key)['enabled'] = False
            box.add(Gtk.Separator())
            box.add(self._group(key, compact=True))
        box.add(self.migrate_button)
        self._preview(self.get_content_area())
