from collections.abc import Callable
from pathlib import Path

from gi.repository import GdkPixbuf, GLib, Gtk

from ..config import valid_icon_path
from .fields import PROVIDERS
from .icons import ICONS, MAX_BYTES, MAX_SIDE, ROOT, load_png, resolve_icon


class IconPicker(Gtk.Grid):
    def __init__(self, changed: Callable[[], None]):
        super().__init__(column_spacing=12, row_spacing=8)
        self.changed = changed
        self.paths: dict[str, str | None] = {}
        self.images: dict[str, Gtk.Image] = {}
        self.sources: dict[str, Gtk.Label] = {}
        self.reset: dict[str, Gtk.Button] = {}
        self.choose: dict[str, Gtk.Button] = {}
        self.attach(Gtk.Label(label='<b>Provider icons</b>', use_markup=True, xalign=0), 0, 0, 5, 1)
        css = Gtk.CssProvider()
        css.load_from_data(b'image { background: #202124; padding: 5px; border-radius: 6px; }')
        for row, (key, name) in enumerate(PROVIDERS.items(), 1):
            image = self.images[key] = Gtk.Image()
            image.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            source = self.sources[key] = Gtk.Label(xalign=0, hexpand=True)
            choose = self.choose[key] = Gtk.Button(label='Choose PNG…')
            choose.get_accessible().set_name(f'Choose {name} icon')
            choose.connect('clicked', self._browse, key)
            reset = self.reset[key] = Gtk.Button(label='Reset')
            reset.get_accessible().set_name(f'Reset {name} icon')
            reset.set_tooltip_text('Use the local default or built-in icon. Files are never deleted.')
            reset.connect('clicked', lambda _, provider=key: self.select(provider, None))
            for col, widget in enumerate((image, Gtk.Label(label=name, xalign=0), source, choose, reset)):
                self.attach(widget, col, row, 1, 1)
        limits = f'Local still PNGs up to {MAX_BYTES // (1024 * 1024)} MiB and {MAX_SIDE} × {MAX_SIDE} px.'
        self.attach(Gtk.Label(label=limits, xalign=0), 0, len(PROVIDERS) + 1, 5, 1)
        self.error = Gtk.Label(xalign=0, wrap=True, max_width_chars=54)
        self.error.get_style_context().add_class('error')
        self.attach(self.error, 0, len(PROVIDERS) + 2, 5, 1)

    def populate(self, paths: dict[str, str | None]) -> None:
        self.paths = paths.copy()
        self.error.set_text('')
        for key in PROVIDERS:
            self._update(key)

    def _update(self, key: str) -> None:
        path = self.paths[key]
        icon, source = resolve_icon(key, path, ROOT / ICONS[key], 22)
        self.images[key].set_from_pixbuf(GdkPixbuf.Pixbuf.new_from_bytes(
            GLib.Bytes.new(icon.tobytes()), GdkPixbuf.Colorspace.RGB, True, 8, 22, 22, 88))
        self.sources[key].set_text('Using default' if path and source != 'Custom' else source)
        self.sources[key].set_tooltip_text(path)
        self.reset[key].set_sensitive(path is not None)

    def select(self, key: str, path: str | None) -> None:
        if path is not None and (not valid_icon_path(path) or load_png(Path(path), 22) is None):
            self.error.set_text('Cannot use this image. Choose another local PNG.')
            return
        self.error.set_text('')
        self.paths[key] = path
        self._update(key)
        self.changed()

    def _browse(self, button: Gtk.Button, key: str) -> None:
        picker = Gtk.FileChooserDialog(title=f'Choose {PROVIDERS[key]} icon', transient_for=self.get_toplevel(),
                                       action=Gtk.FileChooserAction.OPEN, modal=True, local_only=True,
                                       destroy_with_parent=True)
        picker.add_buttons('_Cancel', Gtk.ResponseType.CANCEL, '_Open', Gtk.ResponseType.ACCEPT)
        png = Gtk.FileFilter()
        png.set_name('PNG images')
        png.add_pattern('*.[pP][nN][gG]')
        picker.add_filter(png)
        try:
            if picker.run() == Gtk.ResponseType.ACCEPT:
                path = picker.get_filename()
                if path:
                    self.select(key, path)
        finally:
            picker.destroy()
