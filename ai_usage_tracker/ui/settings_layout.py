from gi.repository import Gtk

from ..version import VERSION
from .fields import Field


PAGES = {
    'general': 'emblem-system', 'providers': 'network-server', 'appearance': 'applications-graphics',
    'notifications': 'preferences-system-notifications', 'updates': 'view-refresh',
    'advanced': 'preferences-system', 'about': 'help-about',
}
HEADINGS = {
    'timezone': 'Date and time', 'launch_on_login': 'Startup and visibility',
    'order': 'Panel layout', 'font_size': 'Size and spacing',
    'automatic': 'Preferences', 'stale_after_failures': 'Refresh failures',
    'warning_percent': 'Alert thresholds', 'show_credits': 'Display',
    'burn_alert_per_minute': 'Spending',
}
ICONS = {
    'timezone': 'mark-location', 'time_format': 'preferences-system-time',
    'launch_on_login': 'system-run', 'show_disconnected': 'view-reveal',
    'enabled': 'system-shutdown', 'credential_source': 'dialog-password',
    'workspace_id': 'folder', 'refresh_seconds': 'view-refresh', 'metric': 'preferences-system-time',
    'alerts_enabled': 'preferences-system-notifications', 'warning_percent': 'dialog-warning',
    'critical_percent': 'dialog-error', 'cooldown_seconds': 'alarm', 'decimals': 'accessories-calculator',
    'show_credits': 'starred', 'show_models': 'view-list', 'order': 'view-sort-ascending',
    'show_icons': 'view-grid', 'font_size': 'format-text-bold', 'icon_size': 'zoom-in',
    'icon_gap': 'object-flip-horizontal', 'provider_gap': 'object-flip-horizontal',
    'highlight_burn': 'weather-clear', 'recovery': 'object-select', 'automatic': 'view-refresh',
    'notify': 'preferences-system-notifications', 'stale_after_failures': 'dialog-warning',
}


def icon(name: str) -> Gtk.Image:
    return Gtk.Image.new_from_icon_name(name + '-symbolic', Gtk.IconSize.MENU)


def sidebar(stack: Gtk.Stack, title: Gtk.Label) -> tuple[Gtk.Box, Gtk.ListBox]:
    rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=215, name='rail')
    nav = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE, margin=12)
    rail.add(nav)
    rail.pack_end(Gtk.Label(label=f'Version {VERSION}', xalign=0, margin=22, name='hint'), False, False, 0)
    pages = [key for key in PAGES if stack.get_child_by_name(key)]
    for key in pages:
        line = Gtk.Box(spacing=10, height_request=32)
        line.add(icon(PAGES[key]))
        line.add(Gtk.Label(label=key.capitalize()))
        nav.add(line)
        line.get_parent().get_accessible().set_name(key.capitalize())

    def sync(stack: Gtk.Stack, _prop) -> None:
        page = stack.get_visible_child_name()
        if page:
            title.set_text(page.capitalize())
            nav.select_row(nav.get_row_at_index(pages.index(page)))

    nav.connect('row-selected', lambda _, row: row and stack.set_visible_child_name(pages[row.get_index()]))
    stack.connect('notify::visible-child-name', sync)
    return rail, nav


class Groups(Gtk.Box):
    def __init__(self, group: str):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.group = group

    def field(self, key: str, field: Field, control: Gtk.Widget) -> Gtk.Grid:
        heading = HEADINGS.get(key)
        if key == 'enabled':
            heading = 'Alerts' if self.group == 'notifications' else 'Monitoring'
        if heading:
            self.add(Gtk.Label(label=heading, name='heading', xalign=0))
            self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, name='group')
            self.add(self.card)
        row = self.row()
        line = Gtk.Box(spacing=12, hexpand=True)
        line.add(icon(ICONS.get(key, 'preferences-system-time')))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
        label = Gtk.Label(label=field.label, xalign=0, wrap=True)
        label.set_mnemonic_widget(control)
        text.add(label)
        text.add(Gtk.Label(label=field.help, name='hint', xalign=0, wrap=True))
        line.pack_start(text, True, True, 0)
        row.attach(line, 0, 0, 1, 1)
        control.set_valign(Gtk.Align.CENTER)
        control.set_halign(Gtk.Align.END)
        row.attach(control, 1, 0, 1, 1)
        return row

    def row(self) -> Gtk.Grid:
        grid = Gtk.Grid(name='setting', column_spacing=12, height_request=54)
        self.card.add(grid)
        return grid


def style(dialog: Gtk.Dialog) -> None:
    dialog.set_name('tracker-settings')
    css = Gtk.CssProvider()
    css.load_from_data(b'''
    #tracker-settings { background: #161616; color: #f5f5f5; font-size: 13px; }
    #tracker-settings #rail { background: #0d0d0d; }
    #tracker-settings list, #tracker-settings notebook, #tracker-settings header,
    #tracker-settings viewport { background: transparent; border: none; color: inherit; }
    #tracker-settings notebook stack { background: #161616; }
    #tracker-settings textview, #tracker-settings textview text { background: #202020; color: #f5f5f5; }
    #tracker-settings textview text selection { background: #1859ad; color: white; }
    #tracker-settings notebook header { margin: 8px 16px 0; }
    #tracker-settings switch image { color: transparent; }
    #tracker-settings check { background: #303030; border-color: #555; }
    #tracker-settings check:checked { background: #1879f5; color: white; }
    #tracker-settings row { padding: 0 10px; border-radius: 6px; color: #cdcdcd; }
    #tracker-settings row:hover { background: #202020; }
    #tracker-settings row:selected { background: #303030; color: white; }
    #tracker-settings #page-title { font-size: 14px; font-weight: 600; }
    #tracker-settings #hint, #tracker-settings #heading { color: #aaa; font-size: 12px; }
    #tracker-settings #heading { margin-top: 12px; font-weight: 600; }
    #tracker-settings image, #tracker-settings tab { color: #ababab; }
    #tracker-settings tab:checked { color: white; }
    #tracker-settings #group { border: 1px solid #292929; border-radius: 9px; padding: 0 16px; }
    #tracker-settings #setting { padding: 7px 0; }
    #tracker-settings #setting + #setting { border-top: 1px solid #292929; }
    #tracker-settings entry, #tracker-settings button {
        background: #242424; border: 1px solid #393939; border-radius: 6px;
        color: #f5f5f5; box-shadow: none; text-shadow: none; min-height: 26px; padding: 1px 10px;
    }
    #tracker-settings button:hover { background: #363636; }
    #tracker-settings button:disabled { color: #929292; }
    #tracker-settings button.link { color: #80baff; }
    #tracker-settings switch { background: #525252; border: none; padding: 2px; min-width: 30px; min-height: 16px; }
    #tracker-settings switch slider { background: white; border: none; min-width: 16px; min-height: 16px; }
    #tracker-settings switch:checked, #tracker-settings button.suggested-action { background: #1879f5; }
    #tracker-settings button.suggested-action:hover { background: #348aff; }
    #tracker-settings entry:focus { border-color: #69adff; }
    #tracker-settings *:focus { outline-color: #83bcff; }
    #tracker-settings .error { color: #ff9089; }
    ''')
    screen = dialog.get_screen()
    Gtk.StyleContext.add_provider_for_screen(screen, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    dialog.connect('destroy', lambda _: Gtk.StyleContext.remove_provider_for_screen(screen, css))
