"""Keyboard and pointer inspection of one read-only Analytics plot."""

from collections.abc import Callable

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

from .chart_plot import Plot, Series


class Chart(Gtk.EventBox):
    def __init__(self) -> None:
        super().__init__(can_focus=True, hexpand=True, above_child=True)
        self._plot: Plot | None = None
        self._series: Series | None = None
        self._selected: int | None = None
        self._pointer: tuple[int, int] | None = None
        grid = Gtk.Grid(column_spacing=10, row_spacing=4)
        self.add(grid)
        scale = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, homogeneous=True)
        self._ticks = [Gtk.Label(xalign=1) for _ in range(5)]
        for label in self._ticks:
            scale.pack_start(label, True, True, 0)
        grid.attach(scale, 0, 0, 1, 1)

        # The previous pixbuf must not become a minimum size on shrink.
        self._area = Gtk.Overlay(hexpand=True, vexpand=True, height_request=120)
        self._area.add(Gtk.Box())
        self._image = Gtk.Image()
        self._area.add_overlay(self._image)
        grid.attach(self._area, 1, 0, 1, 1)
        axis = Gtk.Box(spacing=8, homogeneous=True)
        self._times = [Gtk.Label(xalign=x, wrap=True) for x in (0, .5, 1)]
        self._times[-1].set_justify(Gtk.Justification.RIGHT)
        self._times[1].set_no_show_all(True)
        for label in self._times:
            axis.pack_start(label, True, True, 0)
        grid.attach(axis, 1, 1, 1, 1)
        self._readout = Gtk.Label(wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                  justify=Gtk.Justification.CENTER)
        grid.attach(self._readout, 0, 2, 2, 1)

        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK
                        | Gdk.EventMask.BUTTON_PRESS_MASK)
        self.connect('motion-notify-event', self._motion)
        self.connect('button-press-event', self._motion)
        self.connect('leave-notify-event', self._leave)
        self.connect('key-press-event', self._key)
        self.connect('focus-in-event', lambda *_: self._focus())
        self.connect('focus-out-event', self._clear)
        self.connect('style-updated', lambda *_: self._render())
        self._area.connect('size-allocate', self._resize)

    def set_plot(self, plot: Plot, stamp: Callable[[float], str],
                 value: Callable[[float], str]) -> None:
        self._plot, self._stamp, self._value = plot, stamp, value
        self.get_accessible().set_name(f'{plot.metric.capitalize()} chart')
        self._render()

    def _resize(self, _, rect: Gdk.Rectangle) -> None:
        if self._series is None or self._base.size != (rect.width, rect.height):
            self._render()
        elif self._pointer is not None:
            self._inspect()

    def _render(self) -> None:
        if self._plot is None:
            return
        width = max(2, self._area.get_allocated_width())
        height = max(10, self._area.get_allocated_height())
        previous = self._series
        series = Series(self._plot, width)
        self._series = series
        color = self.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        dark = color.red + color.green + color.blue > 1.5
        self._base = series.render(height, dark)
        for i, label in enumerate(self._ticks):
            tick = series.high - (series.high - series.low) * i / 4
            label.set_text(self._value(tick) if series.marks else '')
        start = self._plot.start
        for label, at in zip(self._times, (start, (start+series.end)/2, series.end)):
            label.set_text(self._stamp(at))
        self._times[1].set_visible(width > 3 * max(
            self.create_pango_layout(label.get_text()).get_pixel_size()[0] + 12
            for label in self._times))
        if self._pointer is not None:
            self._select(self._hit())
            return
        index = self._selected
        if previous and index is not None and previous.plot.metric == series.plot.metric:
            mark = previous.marks[index]
            segment = range(series.count) if index < previous.count else range(series.count, len(series.marks))
            self._select(next((i for i in segment if series.marks[i] == mark), None))
        else:
            self._select(None)

    def _select(self, index: int | None) -> None:
        series = self._series
        if series is None:
            return
        self._selected = index
        image = self._base
        text = 'Hover or use ← →' if series.marks else 'No readings in this range'
        if series.plot.forecast:
            text += ' · Forecast: dashed'
        if index is not None:
            mark = series.marks[index]
            time = self._stamp(mark.start)
            if mark.end != mark.start:
                time += ' – ' + self._stamp(mark.end)
            prefix = 'Forecast · ' if index >= series.count else ''
            text = f'{prefix}{self._value(mark.value)} · {time}'
            image = series.cursor(image, index)
        self._readout.set_text(text)
        self.set_tooltip_text(text if index is not None else None)
        self.get_accessible().set_description(text)
        self._image.set_from_pixbuf(GdkPixbuf.Pixbuf.new_from_bytes(
            GLib.Bytes.new(image.tobytes()), GdkPixbuf.Colorspace.RGB, True, 8,
            image.width, image.height, 4 * image.width))

    def _motion(self, _, event: Gdk.Event) -> None:
        if event.type == Gdk.EventType.BUTTON_PRESS:
            self.grab_focus()
        self._pointer = int(event.x), int(event.y)
        self._inspect()

    def _hit(self) -> int | None:
        if self._series is None or self._pointer is None:
            return None
        point = self.translate_coordinates(self._area, *self._pointer)
        if point is None:
            return None
        x, y = point
        return self._series.hit(x, y) if 0 <= y < self._base.height else None

    def _inspect(self) -> None:
        index = self._hit()
        if index != self._selected:
            self._select(index)

    def _leave(self, *_args) -> None:
        if self._pointer is not None:
            self._clear()

    def _clear(self, *_args) -> None:
        self._pointer = None
        self._select(None)

    def _focus(self) -> None:
        if self._series and self._series.count and self._selected is None:
            self._select(self._series.count - 1)

    def _key(self, _, event: Gdk.EventKey) -> bool:
        if not self._series or not self._series.marks:
            return False
        last = len(self._series.marks) - 1
        current = self._selected
        destinations = {
            Gdk.KEY_Home: 0, Gdk.KEY_End: last,
            Gdk.KEY_Left: last if current is None else max(0, current - 1),
            Gdk.KEY_Right: 0 if current is None else min(last, current + 1),
        }
        if event.keyval not in destinations:
            return False
        self._pointer = None
        self._select(destinations[event.keyval])
        return True
