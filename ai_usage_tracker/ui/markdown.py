"""Small release-note subset. Only fixed GTK text styles, never markup or URIs."""

import re

from gi.repository import Gtk, Pango

_BLOCK = re.compile(r'^( *)(#{1,6}|[-+*]|[0-9]+[.)])[ \t]+')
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
        offset = 0
        for match in _INLINE.finditer(line):
            buffer.insert(buffer.get_end_iter(), line[offset:match.start()])
            token = match[0]
            width = 2 if token.startswith(('**', '__')) else 1
            tag = 'code' if token.startswith('`') else 'strong' if width == 2 else 'emphasis'
            buffer.insert_with_tags_by_name(buffer.get_end_iter(), token[width:-width], tag)
            offset = match.end()
        buffer.insert(buffer.get_end_iter(), line[offset:])
        if block:
            style = 'heading' if block[2].startswith('#') else 'list'
            buffer.apply_tag_by_name(style, buffer.get_iter_at_offset(start), buffer.get_end_iter())
    buffer.place_cursor(buffer.get_start_iter())
    return buffer
