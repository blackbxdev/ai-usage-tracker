"""Release notes with fixed GTK styles and user-activated project links."""

import re
from bisect import bisect_left

from gi.repository import Gdk, Gio, GLib, Gtk, Pango

_BLOCK = re.compile(r'^( *)(#{1,6}|[-+*]|[0-9]+[.)])[ \t]+')
# Keep code spans intact. Separate simple HTTPS destinations before styling labels;
# images, escaped brackets and unsupported syntax remain ordinary text.
_LINK_OR_CODE = re.compile(
    r'`[^`]+`|(?<![!\\])\[(?!\s)([^\[\]`]+)\]'
    r'\((https://[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*(?:[/?#][^\s()`<>\\]*)?)\)'
)
_PROJECT = 'https://github.com/blackbxdev/ai-usage-tracker/'
_VERSION = r'v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}'
_PATH = re.compile(
    rf'blob/{_VERSION}/README\.md|compare/{_VERSION}\.\.\.{_VERSION}|releases/tag/{_VERSION}'
)
_INLINE = re.compile(r'`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*|(?<!\w)(?:__[^_]+__|_[^_]+_)(?!\w)')


def render_notes(source: str) -> Gtk.TextBuffer:
    buffer = Gtk.TextBuffer()
    buffer.create_tag('heading', weight=Pango.Weight.BOLD, scale=1.2, pixels_below_lines=4)
    buffer.create_tag('list', left_margin=20, indent=-12)
    buffer.create_tag('strong', weight=Pango.Weight.BOLD)
    buffer.create_tag('emphasis', style=Pango.Style.ITALIC)
    buffer.create_tag('code', family='monospace')
    text = source.replace('\x00', '').replace('\r\n', '\n')
    # Bound GTK tag work even for pathological, densely formatted notes.
    if text.count('\n') > 1500 or sum(text.count(c) for c in '*_`') > 4096:
        buffer.set_text(text)
        return buffer

    fenced = False
    first = True
    for line in text.split('\n'):
        if line.lstrip().startswith('```'):
            fenced = not fenced
            continue
        if not first:
            buffer.insert(buffer.get_end_iter(), '\n')
        first = False
        if fenced:
            buffer.insert_with_tags_by_name(buffer.get_end_iter(), line, 'code')
            continue
        start = buffer.get_char_count()
        block = _BLOCK.match(line)
        if block:
            marker = block[2]
            line = line[block.end():]
            if not marker.startswith('#'):
                line = block[1] + ('•' if marker in '-+*' else marker) + ' ' + line
        links: list[tuple[int, int, str]] = []
        removed = 0

        def label(match: re.Match[str]) -> str:
            nonlocal removed
            if not match[1]:
                return match[0]
            left = match.start() - removed
            removed += len(match[0]) - len(match[1])
            if match[2].startswith(_PROJECT) and '\x00' not in source:
                path = match[2][len(_PROJECT):]
                if _PATH.fullmatch(path):
                    links.append((left, left + len(match[1]), path))
            return match[1]

        line = _LINK_OR_CODE.sub(label, line)
        delimiters: list[int] = []
        offset = 0
        for match in _INLINE.finditer(line):
            buffer.insert(buffer.get_end_iter(), line[offset:match.start()])
            token = match[0]
            width = 2 if token.startswith(('**', '__')) else 1
            delimiters.extend(range(match.start(), match.start() + width))
            delimiters.extend(range(match.end() - width, match.end()))
            tag = 'code' if token.startswith('`') else 'strong' if width == 2 else 'emphasis'
            buffer.insert_with_tags_by_name(buffer.get_end_iter(), token[width:-width], tag)
            offset = match.end()
        buffer.insert(buffer.get_end_iter(), line[offset:])
        # Translate label boundaries past removed emphasis/code delimiters.
        for left, right, path in links:
            tag = buffer.get_tag_table().lookup(path) or buffer.create_tag(path, underline=Pango.Underline.SINGLE)
            first_char = buffer.get_iter_at_offset(start + left - bisect_left(delimiters, left))
            last_char = buffer.get_iter_at_offset(start + right - bisect_left(delimiters, right))
            buffer.apply_tag(tag, first_char, last_char)
        if block:
            style = 'heading' if block[2].startswith('#') else 'list'
            buffer.apply_tag_by_name(style, buffer.get_iter_at_offset(start), buffer.get_end_iter())
    buffer.place_cursor(buffer.get_start_iter())
    return buffer


def _link_at(position: Gtk.TextIter) -> Gtk.TextTag | None:
    return next((tag for tag in position.get_tags() if _PATH.fullmatch(tag.props.name)), None)


def _open(tag: Gtk.TextTag) -> None:
    try:
        Gio.AppInfo.launch_default_for_uri(_PROJECT + tag.props.name, None)
    except GLib.Error:
        Gdk.beep()


class NotesView(Gtk.TextView):
    def __init__(self) -> None:
        super().__init__(editable=False, accepts_tab=False, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                         left_margin=8, right_margin=8, top_margin=8, bottom_margin=8)
        self.get_accessible().set_name('Release notes')
        self.get_accessible().set_description('Tab between project links. Press Enter to open.')
        self._pressed: Gtk.TextTag | None = None
        self.connect('event-after', self._pointer)
        self.connect('key-press-event', self._key)

    def _pointer(self, view: Gtk.TextView, event: Gdk.Event) -> None:
        if event.type not in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
            return
        pressed, self._pressed = self._pressed, None
        if event.get_button()[1] != 1 or event.window != self.get_window(Gtk.TextWindowType.TEXT):
            return
        x, y = self.window_to_buffer_coords(Gtk.TextWindowType.TEXT, int(event.x), int(event.y))
        inside, position, _ = self.get_iter_at_position(x, y)
        tag = _link_at(position) if inside else None
        if event.type == Gdk.EventType.BUTTON_PRESS:
            self._pressed = tag
        elif tag and tag == pressed and not self.get_buffer().get_has_selection():
            _open(tag)

    def _key(self, view: Gtk.TextView, event: Gdk.EventKey) -> bool:
        buf = self.get_buffer()
        position = buf.get_iter_at_mark(buf.get_insert())
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and not buf.get_has_selection():
            tag = _link_at(position)
            if tag:
                _open(tag)
                return True
        if event.keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            reverse = event.keyval == Gdk.KEY_ISO_Left_Tab or event.state & Gdk.ModifierType.SHIFT_MASK
            advance = position.backward_to_tag_toggle if reverse else position.forward_to_tag_toggle
            while advance(None):
                tag = _link_at(position)
                if tag and position.starts_tag(tag):
                    buf.place_cursor(position)
                    self.scroll_mark_onscreen(buf.get_insert())
                    return True
        return False
